// What the detailed half of /admin does while its numbers are being counted, when one count
// fails, and when no answer comes at all.
import { dashboardRefreshMs, panelObject, panelRows, panelSentence, type PanelsReport } from "@/lib/adminDashboardPanels";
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
