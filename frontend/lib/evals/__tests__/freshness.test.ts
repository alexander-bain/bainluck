import { execFileSync } from "node:child_process";
import path from "node:path";
import { COMBINATIONS_COPY } from "@/lib/evals/copy";
import {
  buildDefaultEvalSources,
  compareScoreboardInventory,
  evaluateEvalsFreshness,
  evaluateWatchersFreshness,
  type EvalSourceRecord,
  type RawScoreboardSnapshot,
} from "@/lib/evals/freshness";
import { buildAdminEvalRows } from "@/lib/evals/programRows";
import SCOREBOARD_RAW from "@/lib/evals/data/scoreboard-2026-11-03.json";
import WATCHERS_RAW from "@/lib/evals/data/watchers-2026-11-06.json";
import { loadScoreboard } from "@/lib/evals/scoreboard";
import { loadWatchers, watcherHealth, type WatcherList } from "@/lib/evals/watchers";

describe("evals freshness registry (Call 572)", () => {
  const PINNED_NOW = new Date("2026-12-23T13:00:00Z");

  beforeEach(() => {
    jest.useFakeTimers();
    jest.setSystemTime(PINNED_NOW);
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  it("classifies fresh, overdue, unavailable, and dated study sources honestly", () => {
    const sources: EvalSourceRecord[] = [
      {
        id: "fresh-rec",
        label: "Fresh recurring",
        file: "fresh.json",
        kind: "recurring",
        evidenceDate: "2026-12-21T12:00:00Z",
        producer: "test",
        cadenceDays: 7,
        sourceIssue: 1,
        ownerLane: "Builder E",
      },
      {
        id: "overdue-rec",
        label: "Overdue recurring",
        file: "overdue.json",
        kind: "recurring",
        evidenceDate: "2026-12-10T12:00:00Z",
        producer: "test",
        cadenceDays: 7,
        sourceIssue: 2,
        ownerLane: "Speed",
      },
      {
        id: "missing-rec",
        label: "Missing recurring",
        file: "missing.json",
        kind: "recurring",
        evidenceDate: null,
        producer: "test",
        cadenceDays: 7,
        sourceIssue: 3,
        ownerLane: "Ops",
      },
      {
        id: "study",
        label: "One-time study",
        file: "study.json",
        kind: "dated_study",
        evidenceDate: "2026-11-05",
        producer: "study",
        cadenceDays: null,
        sourceIssue: 4,
        ownerLane: "Builder E",
      },
    ];

    const report = evaluateEvalsFreshness(PINNED_NOW, sources);
    expect(report.counts).toEqual({
      total: 4,
      fresh: 1,
      overdue: 1,
      datedStudy: 1,
      unavailable: 1,
    });
    expect(report.entries.map((e) => [e.id, e.status])).toEqual([
      ["fresh-rec", "fresh"],
      ["overdue-rec", "overdue"],
      ["missing-rec", "unavailable"],
      ["study", "dated_study"],
    ]);
  });

  it("never resets evidenceDate when re-evaluated at a later timestamp", () => {
    const before = evaluateEvalsFreshness(new Date("2026-12-14T00:00:00Z"));
    const after = evaluateEvalsFreshness(new Date("2027-01-15T00:00:00Z"));
    const byIdBefore = Object.fromEntries(before.entries.map((e) => [e.id, e.evidenceDate]));
    const byIdAfter = Object.fromEntries(after.entries.map((e) => [e.id, e.evidenceDate]));
    expect(byIdAfter).toEqual(byIdBefore);
    expect(after.counts.overdue).toBeGreaterThan(before.counts.overdue);
  });

  it("recovers cleanly when late data arrives with a newer evidence date", () => {
    const list = loadWatchers()!;
    const current = watcherHealth(list, PINNED_NOW);
    expect(current.working).toBe(9); // all 9 dated watchers refreshed Dec 23 UTC
    expect(current.foundProblems).toBe(9);
    expect(current.overdue).toBe(0);
    expect(current.unknown).toBe(3);

    const staleList: WatcherList = {
      ...list,
      watchers: list.watchers.map((w) =>
        w.id === "grid-sentinel-daily" && w.verdict
          ? { ...w, verdict: { ...w.verdict, runAt: "2026-12-13T07:28:50Z" } }
          : w
      ),
    };
    const stale = watcherHealth(staleList, PINNED_NOW);
    expect(stale.working).toBe(8);
    expect(stale.overdue).toBe(1);

    const recoveredList: WatcherList = {
      ...staleList,
      watchers: staleList.watchers.map((w) =>
        w.verdict
          ? {
              ...w,
              verdict: {
                ...w.verdict,
                runAt: "2026-12-23T07:28:47Z",
              },
            }
          : w
      ),
    };
    const recovered = watcherHealth(recoveredList, PINNED_NOW);
    expect(recovered.working).toBe(9);
    expect(recovered.overdue).toBe(0);
  });

  it("keeps programRows and watcherHealth in exact agreement on overdue counts", () => {
    const watchers = loadWatchers()!;
    const staleNow = new Date("2026-12-25T07:00:00Z");
    const health = watcherHealth(watchers, staleNow);
    expect(health.overdue).toBeGreaterThan(0);
    const rows = buildAdminEvalRows({
      forward: { status: "unavailable" },
      watchers,
      now: staleNow,
    });
    const codeRow = rows.find((r) => r.id === "code-checks")!;
    expect(codeRow.status).toBe("missed");
    expect(codeRow.todayText).toContain(`${health.working}/${health.total} watchers`);
    expect(codeRow.todayText).toContain(`${health.overdue} overdue`);
    const watcherItem = codeRow.breakdown!.items.find((i) => i.label === "Live site watchers")!;
    expect(watcherItem.note).toContain(`${health.overdue} overdue`);
  });

  it("tracks all 20 committed /evals files and keeps watcher group unavailable while 3 lack receipts", () => {
    const report = evaluateEvalsFreshness(PINNED_NOW, buildDefaultEvalSources());
    expect(report.counts.total).toBe(20);
    expect(report.counts.unavailable).toBe(1); // watchers: 9 fresh, 0 overdue, 3 missing
    // Partial coverage (9 fresh, 0 overdue, 3 missing) must stay unavailable at group level.
    expect(report.entries.find((e) => e.id === "watchers")?.status).toBe("unavailable");
    expect(report.entries.find((e) => e.id === "watchers")?.evidenceDate).toBe("2026-12-23T15:12:06Z");
    expect(report.watcherSummary).toMatchObject({
      total: 12,
      fresh: 9,
      overdue: 0,
      stopped: 0,
      missing: 3,
      status: "unavailable",
    });
    expect(report.entries.find((e) => e.id === "scoreboard")?.status).toBe("overdue");
    expect(report.entries.find((e) => e.id === "speed")?.ownerLane).toBe("Builder E");
    expect(report.entries.find((e) => e.id === "card-quality")?.status).toBe("fresh");
    expect(report.entries.find((e) => e.id === "combinations-study")?.status).toBe("dated_study");
    expect(report.entries.find((e) => e.id === "cu-fault-library")?.status).toBe("dated_study");
  });

  it("flips anchor-schedule-sentinel-daily and matching-reconciliation at exact elapsed 48 hours and catches the 71-hour control", () => {
    const atAnchor48h = new Date("2026-12-25T06:42:33Z");
    const anchorExact = evaluateEvalsFreshness(atAnchor48h, buildDefaultEvalSources());
    expect(anchorExact.watcherSummary).toMatchObject({ fresh: 9, overdue: 0, missing: 3, status: "unavailable" });

    const pastAnchor48h = new Date("2026-12-25T06:42:34Z");
    const anchorPast = evaluateEvalsFreshness(pastAnchor48h, buildDefaultEvalSources());
    expect(anchorPast.watcherSummary).toMatchObject({ fresh: 8, overdue: 1, missing: 3, status: "overdue" });

    const atMatching48h = new Date("2026-12-25T15:12:06Z");
    const matchingExact = evaluateEvalsFreshness(atMatching48h, buildDefaultEvalSources());
    expect(matchingExact.watcherSummary).toMatchObject({ fresh: 1, overdue: 8, missing: 3, status: "overdue" });

    const pastMatching48h = new Date("2026-12-25T15:12:07Z");
    const matchingPast = evaluateEvalsFreshness(pastMatching48h, buildDefaultEvalSources());
    expect(matchingPast.watcherSummary).toMatchObject({ fresh: 0, overdue: 9, missing: 3, status: "overdue" });

    // Checker's 71-hour control when all dated watchers are reset to Nov 17/Nov 6.
    const novCopy = JSON.parse(JSON.stringify(WATCHERS_RAW));
    const novDates: Record<string, string> = {
      "data-quality-watchdog": "2026-11-17T01:10:36Z",
      "matching-reconciliation": "2026-11-17T13:28:08Z",
      "anchor-schedule-sentinel-daily": "2026-11-17T06:44:35Z",
      "flow-sentinel-daily": "2026-11-17T07:22:17Z",
      "grid-sentinel-daily": "2026-11-06T07:42:15Z",
      "tournament-register-sentinel-daily": "2026-11-17T07:46:59Z",
      "horizon-sentinel-daily": "2026-11-17T07:47:08Z",
      "board-sentinel-daily": "2026-11-17T07:59:39Z",
      "schedule-sentinel-daily": "2026-11-17T08:00:40Z",
    };
    for (const w of novCopy.watchers) {
      if (w.verdict && novDates[w.id]) w.verdict.run_at = novDates[w.id];
    }
    const at71h = new Date("2026-11-20T12:28:08Z");
    const summary71 = evaluateWatchersFreshness(novCopy, at71h);
    expect(summary71).toMatchObject({ fresh: 0, overdue: 9, missing: 3, status: "overdue" });
    const baseList = loadWatchers()!;
    const novList: WatcherList = {
      ...baseList,
      watchers: baseList.watchers.map((w) =>
        w.verdict && novDates[w.id]
          ? { ...w, verdict: { ...w.verdict, runAt: novDates[w.id] } }
          : w
      ),
    };
    const health71 = watcherHealth(novList, at71h);
    expect(health71).toMatchObject({ working: 0, overdue: 9, unknown: 3 });
  });

  it("CLI uses Pacific calendar date for inventoryDate and evaluates watchers individually", () => {
    const script = path.resolve(process.cwd(), "scripts", "check-evals-freshness.mjs");
    const out = execFileSync(
      process.execPath,
      [script, "--as-of", "2026-12-23T05:00:00-08:00", "--json", "--skip-scoreboard-diff"],
      { encoding: "utf8" }
    );
    const parsed = JSON.parse(out);
    // The script keeps its own copy of the list: same records, same dates.
    expect(
      parsed.entries.map((e: { id: string; evidenceDate: string }) => [e.id, e.evidenceDate]).sort()
    ).toEqual(buildDefaultEvalSources().map((e) => [e.id, e.evidenceDate]).sort());
    expect(parsed.entries.find((e: { id: string }) => e.id === "watchers").status).toBe("unavailable");
    expect(parsed.entries.find((e: { id: string }) => e.id === "speed").ownerLane).toBe("Builder E");
    expect(parsed.watcherSummary).toMatchObject({ fresh: 9, overdue: 0, missing: 3, status: "unavailable" });

    // Confirm Pacific inventoryDate matches 2026-12-22 even though UTC is 2026-12-23T01:00:00Z,
    // and reconciled scoreboard inventory stays IN SYNC while lastResultDate remains overdue Nov 3.
    const outWithDiff = execFileSync(
      process.execPath,
      [script, "--as-of", "2026-12-22T17:00:00-08:00", "--json"],
      { encoding: "utf8" }
    );
    const parsedDiff = JSON.parse(outWithDiff);
    expect(parsedDiff.entries.find((e: { id: string }) => e.id === "scoreboard").status).toBe("overdue");
    expect(parsedDiff.scoreboardInventoryDrift.hasDrift).toBe(false);
    expect(parsedDiff.scoreboardInventoryDrift.inventoryDate).toBe("2026-12-22");
    expect(parsedDiff.scoreboardInventoryDrift.lastResultDate).toBe("2026-11-03");
  });

  it("never counts old committed readings as measured today and never flips Missed to Met when watchers are missing", () => {
    const scoreboard = loadScoreboard()!;
    const watchers = loadWatchers()!;

    const withBoth = buildAdminEvalRows({
      forward: { status: "unavailable" },
      latency: null,
      guessSummary: null,
      scoreboard,
      watchers,
      now: PINNED_NOW,
    });
    // pages-open-fast was measured on Dec 23 PT (PINNED_NOW's date); the other two are older recorded.
    expect(withBoth.filter((r) => r.status !== "unmeasured" && r.measuredToday).map((r) => r.id)).toEqual([
      "pages-open-fast",
    ]);
    expect(withBoth.filter((r) => r.status !== "unmeasured" && !r.measuredToday)).toHaveLength(2);
    expect(withBoth.find((r) => r.id === "code-checks")?.status).toBe("missed");

    // Next day (Dec 24 PT): none of the committed readings count as measured today.
    const nextDay = buildAdminEvalRows({
      forward: { status: "unavailable" },
      latency: null,
      guessSummary: null,
      scoreboard,
      watchers,
      now: new Date("2026-12-24T13:00:00Z"),
    });
    expect(nextDay.filter((r) => r.status !== "unmeasured" && r.measuredToday)).toHaveLength(0);
    expect(nextDay.filter((r) => r.status !== "unmeasured" && !r.measuredToday)).toHaveLength(3);

    // Losing the watcher source while keeping 40/40 scoreboard must stay Missed.
    const withoutWatchers = buildAdminEvalRows({
      forward: { status: "unavailable" },
      latency: null,
      guessSummary: null,
      scoreboard,
      watchers: null,
      now: PINNED_NOW,
    });
    const codeMissingWatchers = withoutWatchers.find((r) => r.id === "code-checks")!;
    expect(codeMissingWatchers.status).toBe("missed");
    expect(codeMissingWatchers.todayText).toContain("watcher record unavailable");
    expect(codeMissingWatchers.breakdown!.items.find((i) => i.label === "Live site watchers")?.value).toBe(
      "Unavailable"
    );
    expect(withoutWatchers.filter((r) => r.status !== "unmeasured" && r.measuredToday).map((r) => r.id)).toEqual([
      "pages-open-fast",
    ]);

    // Losing both scoreboard and watchers leaves source coverage (older recorded) and speed (Dec 23 PT).
    const withoutBoth = buildAdminEvalRows({
      forward: { status: "unavailable" },
      latency: null,
      guessSummary: null,
      scoreboard: null,
      watchers: null,
      now: PINNED_NOW,
    });
    expect(withoutBoth.find((r) => r.id === "code-checks")?.status).toBe("unmeasured");
    expect(withoutBoth.filter((r) => r.status !== "unmeasured" && r.measuredToday).map((r) => r.id)).toEqual([
      "pages-open-fast",
    ]);
    expect(withoutBoth.filter((r) => r.status !== "unmeasured" && !r.measuredToday)).toHaveLength(1);
  });

  it("marks Wave 7B calibration wording as historical without claiming next-wave calibration", () => {
    const modelLabel = COMBINATIONS_COPY.waveSevenB.statComboBrierModel;
    const allLabel = COMBINATIONS_COPY.waveSevenB.statComboBrierAll;
    expect(modelLabel).not.toMatch(/calibrated in next wave/i);
    expect(allLabel).not.toMatch(/calibrated in next wave/i);
    expect(modelLabel).toMatch(/historical plan/i);
    expect(allLabel).toMatch(/historical plan/i);
    expect(modelLabel).not.toContain("—");
    expect(allLabel).not.toContain("—");
  });

  it("detects scoreboard inventory drift while preserving lastResultDate separately from inventoryDate", () => {
    const generated = SCOREBOARD_RAW as RawScoreboardSnapshot;
    const committed: RawScoreboardSnapshot = JSON.parse(JSON.stringify(SCOREBOARD_RAW));
    committed.families = committed.families.filter((f) => f.canonical !== "guess_card_quality");
    const cal = committed.families.find((f) => f.canonical === "calibration_population_integrity")!;
    cal.cases = 227;
    cal.members = cal.members.filter(
      (m) => !["blend_replay_export", "blend_scorer", "blend_replay_reliability"].includes(m.name)
    );
    committed.registry.registered = 110;
    committed.registry.unregistered = 0;
    committed.registry.unregistered_names = [];

    const diff = compareScoreboardInventory(committed, generated, "2026-12-22");
    expect(diff.hasDrift).toBe(true);
    expect(diff.lastResultDate).toBe("2026-11-03");
    expect(diff.inventoryDate).toBe("2026-12-22");
    expect(diff.committedFamilies).toBe(10);
    expect(diff.generatedFamilies).toBe(11);
    expect(diff.committedRegistered).toBe(110);
    expect(diff.generatedRegistered).toBe(114);
    expect(diff.committedUnregistered).toBe(0);
    expect(diff.generatedUnregistered).toBe(10);
    expect(diff.addedFamilies).toEqual(["guess_card_quality"]);
    expect(diff.changedFamilies).toEqual([
      {
        canonical: "calibration_population_integrity",
        committedCases: 227,
        generatedCases: 228,
        addedMembers: ["blend_replay_export", "blend_replay_reliability", "blend_scorer"],
        removedMembers: [],
      },
    ]);
    expect(
      diff.unrecordedMembers.filter((m) => m.canonical === "guess_card_quality")
    ).toEqual([
      { canonical: "guess_card_quality", name: "guess_card_quality", cases: 208 },
    ]);
  });
});
