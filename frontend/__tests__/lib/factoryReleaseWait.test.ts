import { appBuildWaitText, releaseStallText } from "@/app/factory/verdict";
import type { Change, FactoryData, Line } from "@/app/factory/types";
import currentIncident from "./fixtures/factory-release-14010.json";
import incident from "./fixtures/factory-release-nov23.json";

function waitingChange(change: { number: number; merged_at: string }, line: Line): Change {
  return {
    ...change, line, builder: "Other", title: "Recorded change", station: "Ship",
    live_at: null, last_activity: change.merged_at, unsure: false, reasons: [],
    side_track: false, timing: null,
  };
}

function replay(generatedAt: string, releasedAt?: string): FactoryData {
  const changes: Change[] = incident.pending
    .filter(change => change.merged_at <= generatedAt)
    .map(change => ({
      ...waitingChange(change, "Server"),
      station: releasedAt ? "Live" : "Ship", live_at: releasedAt ?? null,
    }));
  return {
    schema_version: 1, generated_at: generatedAt, observed_since: incident.first_publication,
    changes, jams: [], stops: [], coverage: [], signals: { tests: "unknown", testflight: "success" },
  };
}

it("shows the stuck release at 1:35 AM PT from fresh CI and the held snapshot", () => {
  const now = "2026-11-23T09:35:00Z";
  const activity = { checkedAt: now, oldestRunningCI: incident.running_since };
  expect(releaseStallText(replay(incident.first_publication), now, activity))
    .toBe("Releases are stuck with 5 merged changes waiting to go live, and the oldest shared check has run for 1 hr 33 min.");
});

it("keeps the sign on at 6 AM PT and clears it after the verified server release", () => {
  const six = "2026-11-23T14:00:00Z";
  expect(releaseStallText(replay(incident.late_publication), six, { checkedAt: six, oldestRunningCI: null }))
    .toBe("Releases are stuck with 13 merged changes waiting to go live.");
  const observedRelease = "2026-11-23T14:24:26Z";
  expect(releaseStallText(
    replay(observedRelease, incident.released_at),
    observedRelease,
    { checkedAt: observedRelease, oldestRunningCI: incident.running_since }
  )).toBeUndefined();
});

it.each(currentIncident.readings)("$name shows its app build queue without a stuck release", (recorded) => {
  const data = replay(recorded.at);
  data.signals.oldest_running_ci_at = recorded.oldest_running_ci_at;
  data.changes = [
    ...recorded.server.map(change => waitingChange(change, "Server")),
    ...currentIncident.waiting_apps
      .filter(change => change.merged_at <= recorded.at)
      .map(change => waitingChange(change, "Apps")),
  ];
  expect(releaseStallText(data, recorded.at)).toBeUndefined();
  expect(appBuildWaitText(data)).toBe(`${recorded.app_count} app changes wait for the next build.`);
});

it.each(["Server", "Website"] as const)("shows a stuck %s release after 45 minutes", line => {
  const now = "2026-11-30T15:45:12Z";
  const data = replay(now);
  const [server] = currentIncident.readings[1].server;
  data.changes = [
    waitingChange(server, line),
    ...currentIncident.waiting_apps.map(change => waitingChange(change, "Apps")),
  ];
  expect(releaseStallText(data, now)).toBe("Releases are stuck with 1 merged change waiting to go live.");
});

it("does not raise the banner from a queue, an old check, or elapsed time after the snapshot", () => {
  const now = "2026-11-30T16:00:00Z";
  const data = replay("2026-11-30T15:25:12Z");
  const [server] = currentIncident.readings[1].server;
  data.changes = Array.from({ length: 5 }, (_, index) =>
    waitingChange({ ...server, number: server.number + index }, "Server"));
  expect(releaseStallText(data, now, {
    checkedAt: now, oldestRunningCI: "2026-11-30T14:00:00Z",
  })).toBeUndefined();
});
