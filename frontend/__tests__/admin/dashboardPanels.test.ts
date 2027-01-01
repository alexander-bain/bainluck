// What the detailed half of /admin does while its numbers are being counted, when one count
// fails, and when no answer comes at all.
import { dashboardRefreshMs, panelObject, panelRows, panelsAge, panelSentence, type PanelInfo, type PanelsReport } from "@/lib/adminDashboardPanels";
import { AdminApiError } from "@/lib/adminFetch";
import { adminErrorSummary } from "@/lib/adminHealthStatus";

const NOW = new Date("2026-01-05T15:00:00Z");
const report = (
  status: PanelsReport["status"],
  item?: Partial<PanelsReport["items"][string]>,
  refreshing = false
): PanelsReport => ({
  status,
  refreshing,
  items: item ? { database: { state: "ready", as_of: null, note: null, ...item } } : {},
});

describe("panel numbers", () => {
  it("an error marker is never read as a row", () => {
    expect(panelRows([{ sport: "curling" }])).toEqual([{ sport: "curling" }]);
    expect(panelRows([])).toEqual([]);
    expect(panelRows([{ error: "Not counted yet." }])).toBeNull();
    expect(panelRows(null)).toBeNull();
    expect(panelRows(undefined)).toBeNull();
    expect(panelRows({ error: "x" } as never)).toBeNull();
    expect(panelObject({ size: 1 })).toEqual({ size: 1 });
    expect(panelObject({ error: "x" })).toBeNull();
    expect(panelObject(undefined)).toBeNull();
  });

  it("asks again soon only while the first count is running", () => {
    expect(dashboardRefreshMs(report("building"))).toBe(5_000);
    for (const r of [report("ready"), report("unavailable"), undefined]) {
      expect(dashboardRefreshMs(r)).toBe(60_000);
    }
  });

  it.each<[string, PanelsReport | undefined, string | null]>([
    ["an older server", undefined, null],
    ["saved numbers unreadable", report("unavailable"), "The saved numbers could not be read. This page will try again."],
    ["being counted", report("building", { state: "waiting" }, true), "Being counted now. This can take a few minutes."],
    ["not counted", report("building", { state: "waiting" }), "Not counted yet. This page will try again."],
    ["missing from the report", report("ready"), "Not counted yet. This page will try again."],
    ["failed", report("ready", { state: "failed", note: "It took too long." }), "It took too long. It will be tried again soon."],
    ["counted today", report("ready", { as_of: "2026-01-05T14:05:00Z" }), "Counted at 2:05 PM UTC."],
    ["older numbers kept", report("ready", { as_of: "2026-01-05T14:05:00Z", note: "x" }),
      "Counted at 2:05 PM UTC. A later try failed, so these may be out of date."],
    ["an unreadable time", report("ready", { as_of: "soon" }), null],
  ])("%s", (_name, r, sentence) => {
    expect(panelSentence(r, "database", NOW)).toBe(sentence);
  });

  it("names the day when the numbers are not from today", () => {
    const older = report("ready", { as_of: "2026-01-03T09:00:00Z" });
    expect(panelSentence(older, "database", NOW)).toMatch(/^Counted at \w{3} 3, 9:00 AM UTC\.$/);
  });
});

describe("several panels in a few words, while they are folded away", () => {
  const ready = (as_of: string, note: string | null = null): PanelInfo => ({ state: "ready", as_of, note });
  const empty = (state: PanelInfo["state"]): PanelInfo => ({ state, as_of: null, note: "x" });
  const recent = "2026-01-05T14:50:00Z";
  const earlier = "2026-01-05T14:05:00Z";
  const old = "2026-01-05T09:00:00Z";

  it.each<[string, PanelInfo[], boolean, string, string | null]>([
    ["all counted", [ready(recent), ready(earlier)], false, "good", "Oldest count 2:05 PM UTC."],
    ["a recount that is not due for worry", [ready(recent), ready(earlier)], true, "good", "Oldest count 2:05 PM UTC."],
    ["a later count failed", [ready(recent), ready(earlier, "x")], false, "warning", "Oldest count 2:05 PM UTC. A later count failed."],
    ["one never counted because it failed", [ready(recent), empty("failed")], false, "warning", "Oldest count 2:50 PM UTC. One count failed."],
    ["both failed", [empty("failed"), empty("failed")], false, "warning", "2 counts failed."],
    ["hours old, and being counted again", [ready(old), ready(recent)], true, "loading", "Oldest count 9:00 AM UTC. Being counted again now."],
    ["hours old, and nobody is counting", [ready(old), ready(recent)], false, "warning", "Oldest count 9:00 AM UTC."],
    ["still on the first count", [ready(recent), empty("waiting")], true, "loading", "Oldest count 2:50 PM UTC. Still counting."],
    ["nothing counted and nobody counting", [empty("waiting"), empty("waiting")], false, "loading", "Not all counted yet."],
    ["a time nobody can read", [ready("soon"), ready("soon")], false, "loading", null],
  ])("%s", (_name, [a, b], refreshing, status, text) => {
    expect(panelsAge({ status: "ready", refreshing, items: { a, b } }, ["a", "b"], NOW)).toEqual({ status, text });
  });

  it("one panel, one missing from the report, none readable, and an older server", () => {
    const one = { status: "ready", refreshing: false, items: { a: ready(recent) } } as const;
    expect(panelsAge(one, ["a"], NOW)).toEqual({ status: "good", text: "Counted at 2:50 PM UTC." });
    expect(panelsAge(one, ["a", "b"], NOW).status).toBe("loading");
    expect(panelsAge(report("unavailable"), ["a"], NOW)).toEqual({ status: "warning", text: "The saved counts could not be read." });
    expect(panelsAge(undefined, ["a"], NOW)).toEqual({ status: "good", text: null });
  });
});

describe("no answer from the server", () => {
  const plain = "The server did not answer in time. This usually clears in a minute or two.";
  it.each<[string, unknown]>([
    ["Safari", new TypeError("Load failed")],
    ["Chrome", new TypeError("Failed to fetch")],
    ["Firefox", new TypeError("NetworkError when attempting to fetch resource.")],
    ["the host's own cut-off page", new AdminApiError(503, "<!DOCTYPE html><html>Application error</html>")],
  ])("%s says what happened", (_name, err) => {
    expect(adminErrorSummary(err)).toBe(plain);
  });

  it("leaves a real answer alone", () => {
    expect(adminErrorSummary(new AdminApiError(503, "Saved numbers unavailable"))).toBe(
      "Admin API error 503: Saved numbers unavailable"
    );
    expect(adminErrorSummary(new Error("Load failed for panel 3"))).toBe("Load failed for panel 3");
  });
});
