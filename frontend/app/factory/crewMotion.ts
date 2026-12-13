import { crewActivity, onActiveFloor, recentlyActive } from "./activity";
import { nameableBuilders, type CrewIdentity, type NameableBuilder } from "./builderNames";
import type { Change, FactoryData, FloorEvent, Line, Station } from "./types";
import type { WorkerState } from "./Worker";

export type CrewMove =
  | "walk" | "carry" | "cheer" | "slump" | "work"
  | "fist-pump" | "sign" | "flex" | "slide" | "cartwheel"
  | "settle" | "hoist" | "clipboard";

export type CrewAction = { identity: NameableBuilder; state: WorkerState; move: CrewMove };

export type FloorCrew = {
  identity: NameableBuilder;
  pose: WorkerState;
  position?: { line: Line; station: Station };
  change?: Change;
};

export function placeCrew(data: FactoryData, now: string, visible: Change[]): FloorCrew[] {
  return nameableBuilders.map(identity => {
    if (identity === "Fable") {
      const look = data.events?.filter(event =>
        (event.kind === "fable" || event.kind === "returned") && recentlyActive(event.observed_at, now),
      ).at(-1);
      return { identity, pose: crewPose(data, identity, now, []).pose,
        position: { line: look?.line ?? "Server", station: "Review" } };
    }
    const changes = visible.filter(change => change.builder === identity).sort((a, b) =>
      Date.parse(b.last_activity) - Date.parse(a.last_activity) || a.number - b.number,
    );
    const status = crewPose(data, identity, now, changes);
    const change = status.change ?? changes.find(onActiveFloor) ??
      changes.find(crate => crate.live_at && recentlyActive(crate.live_at, now));
    const post = data.crew_posts?.[identity];
    return change
      ? { identity, pose: status.pose, change, position: { line: change.line, station: change.station } }
      : { identity, pose: post && recentlyActive(post.at, now) ? status.pose : "asleep" };
  });
}

function leftLastBenchCrate(event: FloorEvent, reading?: FactoryData) {
  if (!reading || event.kind !== "move" || event.from !== "Write" ||
      Date.parse(event.observed_at) !== Date.parse(reading.generated_at)) return false;
  const departures = reading.events?.filter(candidate =>
    candidate.kind === "move" && candidate.builder === "C" && candidate.from === "Write" &&
    candidate.station !== "Write" && candidate.observed_at === event.observed_at,
  );
  return departures?.length === 1 && departures[0].number === event.number &&
    departures[0].line === event.line && departures[0].station === event.station &&
    !reading.changes.some(change =>
      change.builder === "C" && change.station === "Write" && onActiveFloor(change),
    );
}

export function crewAction(event: FloorEvent, reading?: FactoryData): CrewAction | undefined {
  if (event.kind === "fable") return { identity: "Fable", state: "working", move: "clipboard" };
  const identity = event.builder;
  if (!identity || identity === "Other" || identity === "Factory") return;
  if (identity === "B" && event.kind === "check" && event.outcome) {
    return { identity, state: event.outcome === "failed" ? "stuck" : "working", move: "sign" };
  }
  if (event.kind === "returned" || (event.kind === "check" && event.outcome === "failed"))
    return { identity, state: "stuck", move: "slump" };
  if (event.kind === "live" || (event.kind === "move" && event.station === "Live")) {
    const move = identity === "S" ? "fist-pump" : identity === "D" ? "flex" : "cheer";
    return { identity, state: "celebrating", move };
  }
  if (event.from && event.from !== event.station) {
    if (identity === "C" && leftLastBenchCrate(event, reading)) {
      return { identity, state: "asleep", move: "settle" };
    }
    const move = identity === "E" ? "slide" : identity === "F" ? "cartwheel" :
      identity === "W" && event.station === "Test" ? "hoist" :
      event.station === "Test" ? "walk" : "carry";
    return { identity, state: "carrying", move };
  }
  if (event.kind === "commit") {
    return { identity, state: "working", move: "work" };
  }
}

export function crewPose(data: FactoryData, identity: CrewIdentity, now: string, changes: Change[]) {
  const recent = (data.events ?? []).filter(event => recentlyActive(event.observed_at, now));
  if (identity === "Fable") {
    return {
      pose: recent.some(event => event.kind === "fable" || event.kind === "returned")
        ? "working" as const : "asleep" as const,
      change: null,
    };
  }
  const active = changes.filter(onActiveFloor);
  const pose = crewActivity(data, now, active);
  if (pose.pose === "carrying") return pose;
  const testing = active.find(change => change.station === "Test" && change.checks_running);
  if (testing) return { pose: "waiting" as const, change: testing };
  const latest = recent.filter(event => event.builder === identity).at(-1);
  if (latest && (latest.kind === "live" || (latest.kind === "move" && latest.station === "Live"))) {
    return { pose: "celebrating" as const, change: changes.find(change => change.number === latest.number) };
  }
  if (latest?.kind === "check" && latest.outcome === "failed" &&
      active.some(change => change.number === latest.number && change.station === "Test")) {
    return { pose: "stuck" as const, change: active.find(change => change.number === latest.number) };
  }
  const post = data.crew_posts?.[identity];
  if (post && recentlyActive(post.at, now)) {
    return pose.pose === "asleep"
      ? { pose: post.waiting_on ? "waiting" as const : "working" as const, change: null }
      : pose;
  }
  if (identity === "C" && !data.changes.some(change =>
    change.builder === "C" && change.station === "Write" && onActiveFloor(change))) {
    return { pose: "asleep" as const, change: null };
  }
  return pose;
}
