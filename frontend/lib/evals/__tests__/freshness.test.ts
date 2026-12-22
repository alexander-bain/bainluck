import {
  buildDefaultEvalSources,
  evaluateEvalsFreshness,
  type EvalSourceRecord,
} from "@/lib/evals/freshness";
import { buildAdminEvalRows } from "@/lib/evals/programRows";
import { loadWatchers, watcherHealth, type WatcherList } from "@/lib/evals/watchers";

describe("evals freshness registry (Call 572)", () => {
  const PINNED_NOW = new Date("2026-12-22T19:00:00Z");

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
    const stale = watcherHealth(list, PINNED_NOW);
    expect(stale.working).toBe(0);
    expect(stale.overdue).toBe(9);

    const recoveredList: WatcherList = {
      ...list,
      watchers: list.watchers.map((w) =>
        w.verdict
          ? {
              ...w,
              verdict: {
                ...w.verdict,
                runAt: "2026-12-22T12:00:00Z",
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
    const health = watcherHealth(watchers, PINNED_NOW);
    const rows = buildAdminEvalRows({
      forward: { status: "unavailable" },
      watchers,
      now: PINNED_NOW,
    });
    const codeRow = rows.find((r) => r.id === "code-checks")!;
    expect(codeRow.status).toBe("missed");
    expect(codeRow.todayText).toContain(`${health.working}/${health.total} watchers`);
    expect(codeRow.todayText).toContain(`${health.overdue} overdue`);
    const watcherItem = codeRow.breakdown!.items.find((i) => i.label === "Live site watchers")!;
    expect(watcherItem.note).toContain(`${health.overdue} overdue`);
  });

  it("tracks all 17 committed /evals files as dated and non-unavailable on master", () => {
    const report = evaluateEvalsFreshness(PINNED_NOW, buildDefaultEvalSources());
    expect(report.counts.total).toBe(17);
    expect(report.counts.unavailable).toBe(0);
    expect(report.entries.find((e) => e.id === "watchers")?.status).toBe("overdue");
    expect(report.entries.find((e) => e.id === "scoreboard")?.status).toBe("overdue");
    expect(report.entries.find((e) => e.id === "card-quality")?.status).toBe("fresh");
    expect(report.entries.find((e) => e.id === "combinations-study")?.status).toBe("dated_study");
  });
});
