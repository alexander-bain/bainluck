// /admin used to print "Load failed" and "Loading dashboard..." together, for ever, and one
// slow count could take the page down. Each state of the detailed half has its own page now.
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

jest.mock("@/hooks", () => ({ usePageTracking: () => {}, useScrollDepth: () => {}, useEngagementTime: () => {} }));
jest.mock("@/components/admin/AdminAuthProvider", () => ({
  useAdminAuth: () => ({ secret: "s", clearSecret: () => {} }),
}));
jest.mock("next/navigation", () => ({ usePathname: () => "/admin", useRouter: () => ({}), useSearchParams: () => new URLSearchParams() }));
// Sections start folded. Open them, so what is inside is checked too. `mockFolded` leaves them as
// a person first sees them.
let mockFolded = false;
jest.mock("@/components/admin/MetricSection", () => {
  const Real = jest.requireActual("@/components/admin/MetricSection").default;
  return {
    __esModule: true,
    default: (props: { question: string; status: string; summary: string; children: React.ReactNode }) =>
      mockFolded ? (
        <section data-question={props.question} data-status={props.status}><Real {...props} defaultExpanded={false} /></section>
      ) : (
        <section data-question={props.question} data-status={props.status}>{props.summary}{props.children}</section>
      ),
  };
});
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

/** One section: its verdict, and its words. */
const section = (html: string, asked: string): [string, string] => {
  const found = html.match(new RegExp(`data-question="${asked.replace("?", "\\?")}" data-status="(\\w+)">(.*?)</section>`));
  return [found![1], found![2].replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim()];
};
const text = (html: string) => html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
const healthy = { ...base.worker, overall_health: "healthy", critical_tasks: [], critical_words: [] };

describe("budget fields that did not come", () => {
  const { budget, current } = base.quota;
  const none = { ...budget, projected_eom: null, projected_surplus: null };
  it.each<[string, unknown]>([
    ["no counts saved yet", { ...base.quota, current: { status: "no_data" }, budget: none }],
    ["counts that could not be read", { ...base.quota, current: { status: "error" }, budget: none }],
    ["counts and projection empty", { current: {}, budget: {}, daily_usage: [] }],
    ["nothing under either", { current: null, budget: null, daily_usage: null }],
    ["no budget half", { current, daily_usage: [] }],
    ["no counts half", { budget }],
    ["no quota at all", undefined],
  ])("%s: the page stands, and says there is no reading", (_name, quota) => {
    const html = render({ data: { ...counted, quota, worker: healthy } });
    expect(html).toContain("There is no reading of the Odds API budget right now");
    expect(html).toContain("curling_cup");
    expect(html).not.toMatch(/NaN|undefined|null|Odds API quota on track/);
    expect(section(html, "Is the Odds API budget on track?")[0]).toBe("warning");
    expect(text(html)).toContain("no reading of the budget");
  });

  it("a whole reading still says what it said", () => {
    const html = render({ data: { ...counted, worker: healthy } });
    expect(html).toContain("Odds API quota on track. 5 under budget at current pace.");
    expect(section(html, "Is the Odds API budget on track?")).toEqual(["good", expect.stringContaining("10% used · 5 projected surplus")]);
  });
});

describe("worker fields that did not come", () => {
  const unread = { task: "poll_curling", status: "error" };
  const good = { task: "poll_darts", health: "healthy", successes_24h: 3, failures_24h: 0 };
  const late = { worker_status: "healthy", overall_health: "unknown", critical_tasks: [], degraded_tasks: [] };
  it.each<[string, unknown, string]>([
    ["the list of jobs", { ...late, tasks: [{ status: "error" }], unread_words: "The job records could not be read." }, "0 healthy, 0 degraded, 0 critical, 1 could not be read"],
    ["one job of two", { ...late, tasks: [unread, good], unread_words: "The record for one job could not be read (X)." }, "1 healthy, 0 degraded, 0 critical, 1 could not be read"],
    ["every job, from a server that called it healthy", { ...late, overall_health: "healthy", tasks: [unread, { ...unread, task: "b" }] }, "0 healthy, 0 degraded, 0 critical, 2 could not be read"],
    ["every field", {}, "0 healthy, 0 degraded, 0 critical"],
    ["the whole half", undefined, "0 healthy, 0 degraded, 0 critical"],
  ])("%s: the page stands, and none of it is called healthy", (_name, worker, tally) => {
    const html = render({ data: { ...counted, worker } });
    expect(text(html)).toContain(tally);
    expect(html).not.toMatch(/NaN|undefined|null|All systems healthy/);
    expect(html).toContain("could not be read");
    expect(html).toContain("curling_cup");
  });

  it("jobs that last ran yesterday: no green anywhere, and the same words everywhere", () => {
    const idle = { task: "poll_curling", health: "no_data", successes_24h: 0, failures_24h: 0 };
    const html = render({ data: { ...counted, worker: { ...healthy, tasks: [idle, { ...idle, task: "b" }] } } });
    const [verdict, words] = section(html, "Are all workers healthy?");
    expect(verdict).toBe("warning");
    expect(words).toContain("No background job has run in the last day.");
    expect(html.split("No background job has run in the last day.").length - 1).toBe(3); // tile, takeaways, section
    expect(text(html)).not.toMatch(/on time|ran in the last day is healthy/);
  });

  it("an unread job is marked so in the table, without invented counts", () => {
    const html = render({ data: { ...counted, worker: { ...late, tasks: [good, unread] } } });
    expect(text(html)).toMatch(/poll_curling NOT READ - - - - poll_darts OK 3 0 - -/);
  });

  it("counts distinct jobs that ran across success, failure, and partial runs, and omits zero totals when unread", () => {
    const mixed = {
      worker_status: "healthy",
      overall_health: "degraded",
      critical_tasks: [],
      degraded_tasks: ["calibration_prices", "precompute_calibration_main"],
      tasks: [
        { task: "idle_job", health: "no_data", successes_24h: 0, failures_24h: 0, incompletes_24h: 0 },
        { task: "poll_odds", health: "healthy", successes_24h: 5, failures_24h: 0, incompletes_24h: 0 },
        { task: "calibration_prices", health: "degraded", successes_24h: 0, failures_24h: 2, incompletes_24h: 0 },
        { task: "precompute_calibration_main", health: "degraded", successes_24h: 0, failures_24h: 0, incompletes_24h: 1 },
      ],
    };
    const mixedText = text(render({ data: { ...counted, worker: mixed } }));
    expect(mixedText).toContain("4 tasks tracked. 3 ran in last 24h.");

    const failedOnly = {
      ...mixed,
      tasks: [{ task: "calibration_prices", health: "degraded", successes_24h: 0, failures_24h: 1 }],
    };
    expect(text(render({ data: { ...counted, worker: failedOnly } }))).toContain(
      "1 task tracked. 1 ran in last 24h.",
    );

    const unreadableList = {
      ...late,
      tasks: [{ status: "error" }],
      unread_words: "The job records could not be read.",
    };
    const unreadableText = text(render({ data: { ...counted, worker: unreadableList } }));
    expect(unreadableText).toContain("The job records could not be read.");
    expect(unreadableText).not.toContain("0 tasks tracked");
    expect(unreadableText).not.toContain("0 ran in last 24h");
  });

  it.each([
    ["unhealthy", "worker_down", "critical"],
    ["unknown", "worker_down", "critical"],
    ["error", "unknown", "warning"],
    ["healthy", "unknown", "warning"],
    ["healthy", "degraded", "warning"],
    ["healthy", "critical", "critical"],
    ["healthy", "healthy", "good"],
  ])("workers %s and jobs %s: %s", (worker_status, overall_health, verdict) => {
    const html = render({ data: { ...counted, worker: { ...healthy, worker_status, overall_health } } });
    expect(section(html, "Are all workers healthy?")[0]).toBe(verdict);
    expect(/are not answering, so prices/.test(html)).toBe(worker_status === "unhealthy" || worker_status === "unknown");
  });
});

describe("how old the database counts are, before anything is opened", () => {
  const STORAGE = "Are infrastructure and markets healthy?";
  const SOURCES = "Do we have data from all sources?";
  const at = (minutes: number) => new Date(Date.parse("2026-01-05T12:00:00Z") - minutes * 60_000).toISOString();
  const panels = (over: object, refreshing = false) => ({
    status: "ready", refreshing, items: { ...items("ready", null, at(5)), ...over },
  });
  const page = (data: object, error?: unknown) => render({ data: { ...counted, worker: healthy, ...data }, error });

  beforeEach(() => {
    mockFolded = true;
    jest.useFakeTimers().setSystemTime(new Date("2026-01-05T12:00:00Z"));
  });
  afterEach(() => {
    mockFolded = false;
    jest.useRealTimers();
  });

  it("counted just now: good, with the time", () => {
    const html = page({ panels: panels({}) });
    expect(section(html, STORAGE)).toEqual(["good", expect.stringContaining("Oldest count 11:55 AM")]);
    expect(section(html, SOURCES)).toEqual(["good", expect.stringContaining("Oldest count 11:55 AM")]);
    expect(text(html)).toContain("Database numbers: Oldest count 11:55 AM");
    expect(html).not.toContain("curling_cup"); // really folded
  });

  it.each<[string, string, string]>([["database", STORAGE, SOURCES], ["futures_coverage", SOURCES, STORAGE]])(
    "a recount of %s that failed is said in the header, the takeaways and its own section",
    (name, mine, other) => {
      const html = page({ panels: panels({ [name]: { state: "ready", as_of: at(40), note: "It took too long to count." } }) });
      expect(section(html, mine)).toEqual(["warning", expect.stringMatching(/Oldest count 11:20 AM.*A later count failed\./)]);
      expect(section(html, other)[0]).toBe("good");
      expect(text(html)).toMatch(/Database numbers: Oldest count 11:20 AM.*A later count failed\./);
      expect(text(html)).toContain("Some database numbers on this page are missing or out of date. Oldest count 11:20 AM");
    }
  );

  it("hours old and being counted again is not good yet", () => {
    const html = page({ panels: panels(items("ready", null, at(300)), true) });
    expect(section(html, STORAGE)).toEqual(["loading", expect.stringContaining("Being counted again now.")]);
  });

  it.each<[string, object, string]>([["waiting", waiting, "loading"], ["failed", failed, "warning"]])(
    "%s with no numbers: never good",
    (_name, data, verdict) => {
      const html = page({ ...data, worker: healthy });
      expect([section(html, STORAGE)[0], section(html, SOURCES)[0]]).toEqual([verdict, verdict]);
    }
  );

  it("the page's own refresh failed: the header keeps the time of what is shown", () => {
    const html = text(page({ panels: panels({}) }, new TypeError("Load failed")));
    expect(html).toContain("The latest try failed. Showing budget and job numbers from 12:00 PM");
    expect(html).toContain("Needs attention");
  });

  it("an older server that sends no ages: no numbers is still not good", () => {
    const html = page({ ...waiting, worker: healthy, panels: undefined });
    expect([section(html, STORAGE)[0], section(html, SOURCES)[0]]).toEqual(["loading", "loading"]);
  });

  it("grid accuracy gives no verdict before it is opened", () => {
    expect(section(page({ panels: panels({}) }), "Is our classification and grid data accurate?")[0]).toBe("unknown");
  });
});
