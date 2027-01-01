/**
 * The four answers at the top of the Health page (#16556). Each must say when it
 * has no reading, and "not due yet" must never look like a failure or a success.
 */
import {
  budgetGlance,
  dailyGameDays,
  siteGlance,
  stockCardsReason,
  workersGlance,
  type GameDayRow,
} from "@/components/admin/atAGlance";
import type { WorkerSection } from "@/lib/adminDashboardReport";

const at = (iso: string) => Date.parse(iso);
const row = (day: string, status: string, source_kind: string, fallback_reason?: string): GameDayRow => ({
  day,
  status,
  source_kind,
  layer1: { fallback_reason },
});

describe("daily readiness", () => {
  // Winter: the writer runs at 7:07 PM PT the evening before, the set locks at 12:05 AM PT.
  const TODAY = "2025-01-10";
  const TOMORROW = "2025-01-11";
  const days = (rows: GameDayRow[], now: string) =>
    dailyGameDays({ end_day: TODAY, rows }, at(now)).map((d) => [d.label, d.tone, d.text]);
  const live = row(TODAY, "frozen", "writer");

  it("afternoon: today is live, tomorrow is not due yet and says when", () => {
    expect(days([live], "2025-01-10T23:00:00Z")).toEqual([
      ["Today", "good", "Live, with freshly written cards"],
      ["Tomorrow", "wait", "Gets written tonight at 7:07 PM PT"],
    ]);
  });

  it("evening: being written, then ready", () => {
    expect(days([live], "2025-01-11T03:30:00Z")[1]).toEqual(["Tomorrow", "wait", "Being written now"]);
    expect(days([live, row(TOMORROW, "draft", "writer")], "2025-01-11T03:40:00Z")[1]).toEqual([
      "Tomorrow",
      "good",
      "Written and ready",
    ]);
  });

  it("evening: warns once the writer has had all its time and left nothing", () => {
    expect(days([live], "2025-01-11T04:07:59Z")[1][1]).toBe("wait");
    expect(days([live], "2025-01-11T04:08:00Z")[1]).toEqual([
      "Tomorrow",
      "warn",
      "Nothing was written. It will run on stock cards unless that changes",
    ]);
  });

  it("just after midnight: today locks in at 12:05, and is only missing after that", () => {
    expect(days([], "2025-01-10T08:02:00Z")[0]).toEqual(["Today", "wait", "Locks in at 12:05 AM PT"]);
    expect(days([], "2025-01-10T08:15:00Z")[0]).toEqual(["Today", "bad", "No game is saved for today"]);
    // People played, but no set was saved. That row is not a game.
    expect(days([row(TODAY, "missing", "missing")], "2025-01-10T20:00:00Z")[0][1]).toBe("bad");
  });

  it("stock cards are a warning with the reason, never a clean bill", () => {
    expect(days([row(TODAY, "frozen", "bank_fallback", "no_written_draft")], "2025-01-10T20:00:00Z")[0]).toEqual([
      "Today",
      "warn",
      "Live on stock cards: nothing had been written",
    ]);
    expect(stockCardsReason("writer_failed: timed out")).toBe("the writer failed (timed out)");
    expect(stockCardsReason("something_new")).toBe("something_new");
    expect(stockCardsReason(null)).toBeNull();
  });

  it("names the right hour in summer too", () => {
    const [, tomorrow] = dailyGameDays(
      { end_day: "2025-07-10", rows: [row("2025-07-10", "frozen", "writer")] },
      at("2025-07-10T20:00:00Z"),
    );
    expect(tomorrow.text).toBe("Gets written tonight at 8:07 PM PT");
  });
});

describe("the other three", () => {
  it("site: up, in trouble, not answering, or still checking", () => {
    const ok = { status: "ready", uptime_seconds: 7_500, checks: { database: "ok", redis: "ok" } };
    expect(siteGlance(ok, false)).toMatchObject({ tone: "good", headline: "Up 2h 5m" });
    expect(siteGlance({ ...ok, checks: { database: "ok", redis: "down" } }, false)).toMatchObject({
      tone: "bad",
      detail: "Cannot reach the cache.",
    });
    expect(siteGlance(undefined, true).tone).toBe("bad");
    expect(siteGlance(undefined, false).tone).toBe("wait");
  });

  it("budget: by where the month will end, not only by what is used", () => {
    const quota = (pct_used: number, projected_surplus: number) => ({ current: { pct_used }, budget: { projected_surplus } });
    expect(budgetGlance(quota(40, 1_200_000))).toMatchObject({ tone: "good", headline: "40% used" });
    expect(budgetGlance(quota(90, 5_000)).tone).toBe("warn");
    expect(budgetGlance(quota(40, -300_000))).toMatchObject({ tone: "bad", detail: "On pace to run out: 300K over by month end." });
    expect(budgetGlance(undefined)).toMatchObject({ tone: "wait", headline: "No reading" });
  });

  it("workers: a job that fails is named in words, never by its code name", () => {
    const words = ["Filling in fight charts has failed 4 times in a row", "B has failed once", "C has failed once"];
    const names = ["backfill_combat_wps", "b_job", "c_job"];
    for (const [tone, sent] of [
      ["bad", { critical_tasks: names, critical_words: words }],
      ["warn", { degraded_tasks: names, degraded_words: words }],
    ] as const) {
      const glance = workersGlance({ worker_status: "healthy", overall_health: "critical", ...sent });
      expect([glance.tone, glance.detail]).toEqual([tone, `${words[0]}. ${words[1]}. And 1 more.`]);
    }
    // A server that does not send the sentences yet.
    expect(
      workersGlance({ worker_status: "healthy", overall_health: "critical", critical_tasks: names.slice(0, 1) }).detail
    ).toBe("backfill combat wps needs a look.");

    expect(workersGlance({ worker_status: "healthy", overall_health: "healthy" }).tone).toBe("good");
    expect(workersGlance({ worker_status: "healthy", overall_health: "critical", critical_tasks: ["a", "b", "c"] })).toEqual({
      tone: "bad",
      headline: "3 failing",
      detail: "a needs a look. b needs a look. And 1 more.",
    });
    expect(workersGlance({ worker_status: "healthy", overall_health: "unknown" }).tone).toBe("warn");
    expect(workersGlance(undefined).tone).toBe("wait");
  });

  it.each([
    ["nothing at all", {}],
    ["no counts saved yet", { current: { status: "no_data" }, budget: { projected_surplus: null } }],
    ["counts that could not be read", { current: { status: "error" }, budget: { projected_surplus: null } }],
    ["no projection", { current: { pct_used: 40 }, budget: null }],
    ["no share used", { current: { pct_used: null }, budget: { projected_surplus: 5 } }],
  ])("budget: %s is no reading, never good news", (_name, quota) => {
    expect(budgetGlance(quota)).toMatchObject({ tone: "wait", headline: "No reading" });
  });

  it.each<[string, WorkerSection, string, string]>([
    ["silent too long", { worker_status: "unhealthy", overall_health: "worker_down" }, "bad", "Not running"],
    ["no check-in saved", { worker_status: "unknown", overall_health: "worker_down" }, "bad", "Not running"],
    ["check-in unreadable", { worker_status: "error", overall_health: "unknown" }, "wait", "No reading"],
    [
      "check-in unreadable, and a job is known to fail",
      { worker_status: "error", overall_health: "critical", critical_tasks: ["a"], critical_words: ["A has failed once"] },
      "bad",
      "1 failing",
    ],
    [
      "one record unreadable",
      { worker_status: "healthy", overall_health: "unknown", unread_words: "The record for one job could not be read." },
      "wait",
      "No reading",
    ],
    // A server that does not count them yet, and called this healthy.
    ["a row with no health", { worker_status: "healthy", overall_health: "healthy", tasks: [{ status: "error" }] }, "wait", "No reading"],
    // Kept from yesterday. Nothing ran today, whatever the server calls it.
    ["old rows only", { worker_status: "healthy", overall_health: "no_data", tasks: [{ task: "a", health: "no_data" }] }, "wait", "No reading"],
    ["old rows only, from a server that said healthy", { worker_status: "healthy", overall_health: "healthy", tasks: [{ task: "a", health: "no_data" }] }, "wait", "No reading"],
    ["old rows and one job that ran", { worker_status: "healthy", overall_health: "healthy", tasks: [{ task: "a", health: "no_data" }, { task: "b", health: "healthy" }] }, "good", "Running"],
    ["no job has reported", { worker_status: "healthy", overall_health: "no_data", tasks: [] }, "wait", "No reading"],
  ])("workers: %s", (_name, worker, tone, headline) => {
    const glance = workersGlance(worker);
    expect(glance).toMatchObject({ tone, headline });
    expect(glance.detail).not.toMatch(/unknown|error|no_data|undefined/);
  });
});
