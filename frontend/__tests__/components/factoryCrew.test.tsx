/** @jest-environment jsdom */

import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import postcss, { type AtRule, type ChildNode } from "postcss";
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import BuilderWaitLamp from "@/app/factory/BuilderWaitLamp";
import EventScene from "@/app/factory/EventScene";
import FactoryFloor from "@/app/factory/FactoryFloor";
import {
  beltFlowing,
  crewActivity,
  duration,
  stopText,
  transferId,
  workshopLight,
} from "@/app/factory/activity";
import { crewAction, crewPose, placeCrew } from "@/app/factory/crewMotion";
import { validateSnapshot } from "@/app/factory/data";
import type { Change, FactoryData, FloorEvent } from "@/app/factory/types";
import { replayDuration, useEventPlayer } from "@/app/factory/playback";
import { useDayReplay } from "@/app/factory/useDayReplay";
import { replayReading, useReplayJournal } from "@/app/factory/replayJournal";
import { builderOfDay, clipboard, hours, injuryHours } from "@/app/factory/signs";
import { factoryTabTitle, floorVerdict } from "@/app/factory/verdict";

// On a loaded hosted machine these tests need longer than jest's own 5 seconds (#14722).
jest.setTimeout(30_000);

jest.mock("@/hooks/usePageTracking", () => ({ usePageTracking: jest.fn() }));
jest.mock("@/hooks/useScrollDepth", () => ({ useScrollDepth: jest.fn() }));
jest.mock("@/hooks/useEngagementTime", () => ({
  useEngagementTime: jest.fn(),
}));

const now = "2026-11-18T18:00:00Z";
const base: Change = {
  number: 12998,
  title: "A short example change",
  builder: "B",
  line: "Server",
  station: "Test",
  unsure: false,
  reasons: [],
  side_track: false,
  last_activity: "2026-11-18T17:58:00Z",
  merged_at: null,
  live_at: null,
  timing: null,
};

const snapshot: FactoryData = {
  schema_version: 1,
  generated_at: now,
  observed_since: "2026-11-18T04:00:00Z",
  changes: [
    { ...base, checks_running: true },
    {
      ...base,
      number: 12999,
      builder: "S",
      station: "Merge line",
      station_since: "2026-11-18T17:20:00Z",
    },
    {
      ...base,
      number: 13000,
      builder: "C",
      station: "Merge line",
      parked: true,
    },
    {
      ...base,
      number: 13001,
      builder: "F",
      line: "Apps",
      station: "Live",
      merged_at: "2026-11-18T17:50:00Z",
      live_at: now,
      live_posted_at: now,
      timing: "reported",
      testflight_build: 5801,
    },
  ],
  transitions: [
    {
      number: 12998,
      line: "Server",
      from: "Write",
      to: "Test",
      at: now,
      observed_at: now,
    },
  ],
  stops: [
    {
      kind: "hold",
      line: "Server",
      station: "Merge line",
      since: "2026-11-18T17:20:00Z",
      count: 1,
      level: "red",
      number: 12999,
      waiting_since: "2026-11-18T17:20:00Z",
      test: "test_floor",
      source: { id: 6994962892, author: "Builder B" },
    },
    {
      kind: "line-stalled",
      line: "Website",
      station: "Merge line",
      since: "2026-11-18T17:19:00Z",
      count: 1,
      level: "amber",
      number: 12997,
      waiting_since: "2026-11-18T17:21:00Z",
    },
  ],
  jams: [],
  signals: { tests: "failing", testflight: "success" },
  coverage: [],
  notes: {
    snapshot_at: now,
    source: "model",
    floor: "The server dock is on hold.",
    stations: {
      Checks: "1 crate in checks.",
      Live: "TestFlight build 5801 is posted.",
    },
  },
};

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  jest.useFakeTimers().setSystemTime(new Date(now));
});
afterEach(() => jest.useRealTimers());

it("keeps each CSS animation name property a bare keyframe name", () => {
  const css = readFileSync(resolve(__dirname, "../../app/factory/factory.module.css"), "utf8");
  const properties = new Set(
    Array.from(css.matchAll(/\banimation(?:-name)?:\s*var\((--[\w-]+)\)/g), match => match[1]),
  );
  const keyframes = Array.from(css.matchAll(/@keyframes\s+([\w-]+)\s*\{/g), match => match[1]);
  expect(properties).toContain("--crew-idle-animation");
  for (const property of properties) {
    const declarations = Array.from(css.matchAll(new RegExp(property + ":\\s*([^;}]+)", "g")));
    expect(declarations.length).toBeGreaterThan(0);
    for (const [, value] of declarations) expect(keyframes).toContain(value.trim());
  }
});

function watchMotion() {
  let reduced = false;
  const listeners = new Set<() => void>();
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    value: jest.fn(() => ({
      get matches() {
        return reduced;
      },
      addEventListener: (_event: string, listener: () => void) =>
        listeners.add(listener),
      removeEventListener: (_event: string, listener: () => void) =>
        listeners.delete(listener),
    })),
  });
  return () => {
    reduced = true;
    listeners.forEach((listener) => listener());
  };
}

it("opens and dismisses today's records on the monitor and keeps them in the phone page", async () => {
  watchMotion();
  const css = postcss.parse(readFileSync(resolve(__dirname, "../../app/factory/factory.module.css"), "utf8"));
  const monitor = css.nodes.find((rule): rule is AtRule =>
    rule.type === "atrule" && rule.name === "media" &&
    rule.params === "(min-width: 1600px) and (min-height: 900px) and (orientation: landscape)",
  );
  const recordsRules = (nodes: ChildNode[]) => nodes
    .filter(rule => rule.type === "rule" && rule.selector.startsWith(".roomRecords"))
    .join("\n");
  const baseRules = recordsRules(css.nodes);
  const style = document.createElement("style");
  // JSDOM does not evaluate media queries. Apply the page's monitor rules explicitly.
  style.textContent = `${baseRules}\n${recordsRules(monitor?.nodes ?? [])}`;
  document.head.append(style);
  const container = document.createElement("div");
  document.body.append(container);
  const root = createRoot(container);
  try {
    await act(async () => root.render(<FactoryFloor data={snapshot} lastGoodAt={now} renderedAt={now} />));
    const toggle = container.querySelector<HTMLButtonElement>('button[aria-controls="factory-records"]')!;
    const records = container.querySelector<HTMLElement>("#factory-records")!;
    expect(toggle.textContent?.trim()).toBe("Today’s records");
    expect(getComputedStyle(toggle).display).toBe("flex");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(getComputedStyle(records).display).toBe("none");

    await act(async () => toggle.click());
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(getComputedStyle(records).display).toBe("block");
    const recordButton = records.querySelector<HTMLButtonElement>("button")!;
    recordButton.focus();
    expect(document.activeElement).toBe(recordButton);
    await act(async () => recordButton.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(getComputedStyle(records).display).toBe("none");
    expect(document.activeElement).toBe(toggle);

    style.textContent = baseRules;
    expect(getComputedStyle(toggle).display).toBe("none");
    expect(getComputedStyle(records).display).toBe("contents");
    expect(records.querySelector("[data-factory-lesson]")?.textContent).toContain("Word of the day");
  } finally {
    await act(async () => root.unmount());
    container.remove();
    style.remove();
  }
});

it("shows two waiting lamps beside their builders even with reduced motion", async () => {
  const reduce = watchMotion();
  const container = document.createElement("div");
  const root = createRoot(container);
  const waitReading = {
    at: now,
    lamps: {
      B: { on: "owner" as const, at: base.last_activity, reason: "The release needs a go-ahead." },
      S: { on: "coordinator" as const, at: now, reason: "The merge window is closed." },
    },
  };
  try {
    await act(async () => root.render(
      <FactoryFloor data={snapshot} lastGoodAt={now} renderedAt={now} waitReading={waitReading} />,
    ));
    const owner = container.querySelector('[data-bay="Test"] [data-waiting-on="owner"]');
    const coordinator = container.querySelector('[data-bay="Merge line"] [data-waiting-on="coordinator"]');
    expect(owner?.textContent).toContain("Waiting on the owner");
    expect(owner?.textContent).toContain("Builder B · 2 minutes");
    expect(coordinator?.textContent).toContain("The merge window is closed.");
    await act(async () => reduce());
    expect(container.querySelectorAll("[data-waiting-on]")).toHaveLength(2);
  } finally {
    await act(async () => root.unmount());
  }
});

it("dates the last lamp read when it was on the previous Pacific day", async () => {
  const container = document.createElement("div");
  const root = createRoot(container);
  const lamp = { on: "owner" as const, at: "2026-11-18T07:55:00Z", reason: "The release needs a go-ahead." };
  const render = (readAt: string) => act(async () =>
    root.render(<BuilderWaitLamp builder="B" lamp={lamp} now={now} readAt={readAt} />),
  );
  try {
    await render("2026-11-18T07:57:00Z");
    expect(container.querySelector("small")?.textContent).toBe("Last read at 11:57 PM PT on Nov 17");

    await render("2026-11-18T17:57:00Z");
    expect(container.querySelector("small")?.textContent).toBe("Last read at 9:57 AM PT");
  } finally {
    await act(async () => root.unmount());
  }
});

it("keeps the same crate, hold, machine queue, build and caption information under reduced motion", async () => {
  const reduce = watchMotion();
  const container = document.createElement("div");
  const root = createRoot(container);
  try {
    await act(async () =>
      root.render(
        <FactoryFloor data={snapshot} lastGoodAt={now} renderedAt={now} />,
      ),
    );
    const floor = container.querySelector("[data-factory]")!;
    expect(floor.getAttribute("data-motion")).toBe("running");
    const text = floor.textContent;
    expect(text).toContain("test_floor");
    expect(text).toContain(
      "#12999 has waited 40 minutes for a merge.",
    );
    expect(text).toContain("TestFlight build 5801 is posted.");
    expect(text).toContain("Written by a model from the counts on this page");
    expect(
      container.querySelector('[aria-label="Side shelves"]')?.textContent,
    ).toContain("Parked 1");
    await act(async () => reduce());
    expect(floor.getAttribute("data-motion")).toBe("paused");
    expect(floor.textContent).toBe(text);
  } finally {
    await act(async () => root.unmount());
  }
});

it("shows carrying, standing in line, working and sleeping from snapshot evidence", () => {
  expect(crewActivity(snapshot, now, [snapshot.changes[0]]).pose).toBe(
    "carrying",
  );
  expect(crewActivity(snapshot, now, [snapshot.changes[1]]).pose).toBe(
    "waiting",
  );
  expect(crewActivity(snapshot, now, []).pose).toBe("asleep");
  expect(
    crewActivity({ ...snapshot, transitions: [] }, now, [snapshot.changes[0]])
      .pose,
  ).toBe("working");
});

it("uses recorded transfers, failed checks and live events for distinct crew moves", () => {
  const change: Omit<FloorEvent, "id"> = {
    kind: "move", number: 12998, line: "Server", builder: "F",
    station: "Test", from: "Write", at: now, observed_at: now,
  };
  const event = { ...change, id: transferId(change) };
  expect(crewAction(event)?.move).toBe("cartwheel");
  expect(crewAction({ ...event, builder: "E" })?.move).toBe("slide");
  expect(crewAction({ ...event, builder: "W" })?.move).toBe("hoist");
  expect(crewAction({ ...event, kind: "check", builder: "B", from: undefined, outcome: "failed" }))
    .toEqual({ identity: "B", state: "stuck", move: "sign" });
  expect(crewAction({ ...event, kind: "check", builder: "E", from: undefined, outcome: "failed" })?.move)
    .toBe("slump");
  expect(crewAction({ ...event, kind: "fable", from: undefined })?.move).toBe("clipboard");
  expect(crewAction({ ...event, kind: "commit", builder: "B", from: undefined })?.move).toBe("work");
  expect(crewAction({ ...event, kind: "live", builder: "S" })?.move).toBe("fist-pump");
  expect(crewAction({ ...event, kind: "live", builder: "D" })?.move).toBe("flex");
  expect(crewAction({ ...event, kind: "deploy", from: undefined })).toBeUndefined();
  const checks = { ...snapshot, transitions: [] };
  expect(crewPose(checks, "B", now, [checks.changes[0]]).pose).toBe("waiting");
  expect(crewPose(checks, "C", now, []).pose).toBe("asleep");
});

it("settles Builder C only when the same reading records the bench clearing", () => {
  const departure: FloorEvent = {
    id: "bench-departure", kind: "move", number: base.number, line: "Server",
    builder: "C", from: "Write", station: "Test", at: now, observed_at: now,
  };
  const moved: Change = { ...base, builder: "C" };
  const reading = { ...snapshot, changes: [moved], events: [departure] };
  expect(crewAction(departure, reading)).toEqual({ identity: "C", state: "asleep", move: "settle" });
  expect(crewAction(departure)?.move).toBe("walk");
  expect(crewAction(departure, { ...reading, generated_at: "2026-11-18T18:01:00Z" })?.move).toBe("walk");
  expect(crewAction(departure, { ...reading, changes: [moved, { ...moved, number: 13042, station: "Write" }] })?.move)
    .toBe("walk");
  expect(crewAction(departure, { ...reading, events: [departure, { ...departure, number: 13042 }] })?.move)
    .toBe("walk");
});

it("shows the recorded outcome on the raised sign and preserves the crate and check count", async () => {
  const check: FloorEvent = {
    id: "finished-check", kind: "check", number: base.number, line: "Server",
    builder: "B", station: "Test", at: now, observed_at: now, outcome: "failed", done: 2, total: 3,
  };
  const container = document.createElement("div");
  const root = createRoot(container);
  const draw = (event: FloorEvent) => act(async () => root.render(
    <EventScene event={event} clipMs={1200} crew={crewAction(event)} foreman="Fable" />,
  ));
  try {
    await draw(check);
    expect(container.querySelector('[data-gesture="sign"]')?.textContent).toContain("Check failed");
    expect(container.textContent).toContain(`#${base.number}`);
    expect(container.textContent).toContain("2 of 3");
    await draw({ ...check, outcome: "passed" });
    expect(container.querySelector('[data-gesture="sign"]')?.textContent).toContain("Check passed");
    await draw({ ...check, kind: "fable", station: "Review", outcome: undefined });
    expect(container.querySelector('[data-gesture="clipboard"]')?.textContent).toContain("Review recorded");
    await draw({ ...check, kind: "commit", station: "Write", outcome: undefined });
    expect(container.textContent).not.toMatch(/Check (passed|failed)|Review recorded/);
  } finally {
    await act(async () => root.unmount());
  }
});

it("keeps each named figure at one supported station or on a rest bench", () => {
  const open: Change[] = [
    { ...base, builder: "B", line: "Server", station: "Test", checks_running: true },
    { ...base, number: 13002, builder: "B", line: "Website", station: "Review", last_activity: "2026-11-18T17:30:00Z" },
    { ...base, number: 13003, builder: "E", line: "Website", station: "Write", last_activity: "2026-11-18T17:30:00Z" },
  ];
  const roster = placeCrew({ ...snapshot, changes: open, transitions: [] }, now, open);
  expect(roster).toHaveLength(8);
  expect(roster.filter(person => person.identity === "B")).toEqual([
    { identity: "B", pose: "waiting", change: open[0], position: { line: "Server", station: "Test" } },
  ]);
  expect(roster).toContainEqual({ identity: "E", pose: "asleep", change: open[2], position: { line: "Website", station: "Write" } });
  expect(roster).toContainEqual({ identity: "W", pose: "asleep" });
});

it("puts the figure’s station and matching crate before the lane check-in", async () => {
  watchMotion();
  const data: FactoryData = {
    ...snapshot,
    transitions: [],
    changes: [
      { ...base, checks_running: true },
      { ...base, number: 13007, station: "Review", last_activity: now },
    ],
    crew_posts: { B: { at: now } },
  };
  const container = document.createElement("div");
  const root = createRoot(container);
  try {
    await act(async () => root.render(<FactoryFloor data={data} lastGoodAt={now} renderedAt={now} />));
    expect(container.querySelector('[data-crew-station="Test"] [data-floor-figure][data-identity="B"]')).not.toBeNull();
    const card = container.querySelector('[data-crew="B"]');
    const station = card?.querySelector('[data-card-station="Test"]');
    expect(station?.textContent).toBe("At Checks · #12998");
    expect(station?.nextElementSibling?.textContent).toBe("Tests are running.");
    const checkIn = card?.querySelector('[data-source="check-in"]');
    expect(checkIn?.textContent).toBe("Posted on NOW at 10:00 AM PT");
    expect(station?.compareDocumentPosition(checkIn!)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(container.querySelector('[data-crew="W"] [data-card-station="rest"]')?.textContent).toBe("At the rest bench");
  } finally {
    await act(async () => root.unmount());
  }
});

it.each([
  { issue: 13580, comment: 7195128914, destination: 13580 },
  { issue: undefined, comment: 6994962892, destination: 12779 },
  { issue: 0, comment: 7195128914, destination: null },
])("uses the snapshot's NOW issue ($issue) for the check-in link", async ({ issue, comment, destination }) => {
  watchMotion();
  const data = validateSnapshot({
    ...snapshot,
    signals: { ...snapshot.signals, now_lines_issue: issue },
    crew_posts: { Factory: { at: now, comment_id: comment } },
  });
  const container = document.createElement("div");
  const root = createRoot(container);
  try {
    await act(async () => root.render(
      <FactoryFloor data={data} lastGoodAt={now} renderedAt={now} />,
    ));
    const checkIn = container.querySelector('[data-crew="Factory"] [data-source="check-in"]');
    expect(checkIn?.textContent).toBe("Posted on NOW at 10:00 AM PT");
    expect(checkIn?.querySelector("a")?.getAttribute("href") ?? null).toBe(
      destination === null
        ? null
        : `https://github.com/alexander-bain/bainluck/issues/${destination}#issuecomment-${comment}`,
    );
  } finally {
    await act(async () => root.unmount());
  }
});

it("shows a signed lane as active without a crate and displays only its recorded wait number", async () => {
  watchMotion();
  const data: FactoryData = {
    ...snapshot,
    changes: [],
    crew_posts: {
      F: { at: "2026-11-18T17:57:00Z" },
      W: { at: "2026-11-18T17:45:00Z", waiting_on: 12998 },
      C: { at: "2026-11-18T17:44:59Z", waiting_on: 12999 },
    },
    speech: {
      F: { source: "facts", mood: "asleep", text: "There is no recent activity for this lane." },
    },
  };
  expect(placeCrew(data, now, [])).toContainEqual({ identity: "F", pose: "working" });
  const container = document.createElement("div");
  const root = createRoot(container);
  try {
    await act(async () => root.render(<FactoryFloor data={data} lastGoodAt={now} renderedAt={now} />));
    const apple = container.querySelector('[data-crew="F"]');
    const spare = container.querySelector('[data-crew="W"]');
    const quiet = container.querySelector('[data-crew="C"]');
    expect(apple?.getAttribute("data-pose")).toBe("working");
    expect(apple?.textContent).toContain("Posted on NOW at 9:57 AM PT");
    expect(apple?.textContent).not.toContain("There is no recent activity");
    expect(spare?.textContent).toContain("Waiting on #12998");
    expect(quiet?.getAttribute("data-pose")).toBe("asleep");
    expect(quiet?.textContent).not.toContain("Waiting on #12999");
  } finally {
    await act(async () => root.unmount());
  }
});

it("leaves enough replay time for three seconds per station on a busy day", () => {
  const event: FloorEvent = {
    id: "move", kind: "move", builder: "D", line: "Server", number: 12998,
    from: "Write", station: "Review", at: now, observed_at: now,
  };
  expect(replayDuration([event], 60_000)).toBe(60_000);
  expect(replayDuration(Array.from({ length: 25 }, (_, index) => ({
    ...event, id: String(index),
  })), 60_000)).toBe(150_000);
});

it("offers the recorded crew cards and replays an earlier move when the fresh floor is quiet", async () => {
  const reduce = watchMotion();
  const rootElement = document.createElement("div");
  const root = createRoot(rootElement);
  const at = "2026-11-18T17:00:00Z";
  const moved: Omit<FloorEvent, "id"> = {
    kind: "move", number: 12998, builder: "B", line: "Website",
    from: "Write", station: "Test", at, observed_at: at,
  };
  await act(async () => root.render(<FactoryFloor data={{
    ...snapshot, changes: [], transitions: [], notes: undefined, stops: [],
    day_replay: { date: "2026-11-18", through: at, events: [{ ...moved, id: transferId(moved) }] },
    crew_week: { since: at, builders: { B: { changes: 2, stations: ["Test"], hours: [9] } } },
  }} lastGoodAt={now} renderedAt={now} />));
  try {
    expect(rootElement.querySelectorAll("[data-crew]")).toHaveLength(9);
    expect(rootElement.querySelector('[data-crew="B"]')?.textContent).toContain("Recorded changes shipped this week2");
    expect(rootElement.textContent).toContain("9:00 AM PT · Website");
    await act(async () => reduce());
    expect(rootElement.querySelector("[data-crew-move]")).toBeNull();
    expect(rootElement.textContent).toContain("9:00 AM PT · Website");
  } finally {
    await act(async () => root.unmount());
  }
});

it("counts deliveries in each Live bay and keeps held changes and quiet drafts off the floor", async () => {
  watchMotion();
  const container = document.createElement("div");
  const root = createRoot(container);
  const showModal = Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, "showModal");
  Object.defineProperty(HTMLDialogElement.prototype, "showModal", {
    configurable: true,
    value(this: HTMLDialogElement) { this.open = true; },
  });
  const waiting: Change = { ...base, station: "Merge line" };
  const shipped = snapshot.changes[3];
  const changes: Change[] = [
    waiting,
    { ...waiting, line: "Website" },
    shipped,
    { ...shipped, line: "Website", testflight_build: undefined },
    { ...base, number: 13070, checks_running: true, held_for_108: true },
    { ...base, number: 12621, station: "Write", parked: true },
  ];
  try {
    await act(async () =>
      root.render(
        <FactoryFloor
          data={{ ...snapshot, changes, stops: [], notes: undefined }}
          lastGoodAt={now}
          renderedAt={now}
        />,
      ),
    );
    expect(container.textContent).not.toMatch(/Shipped today|On the floor now|Busiest station/);
    for (const line of ["Website", "Apps"]) {
      const row = container.querySelector(`[data-factory-row="${line}"]`)!;
      const live = row.querySelector('[data-bay="Live"]')!;
      expect(live.textContent).toContain("1 shipped");
      expect(live.querySelector(`[data-crate="${shipped.number}"]`)).not.toBeNull();
    }
    const shelf = container.querySelector('[aria-label="Side shelves"]')!;
    expect(shelf.textContent).toContain("Held for 1.0.8 1");
    expect(shelf.textContent).toContain("Parked 1");
    expect(container.querySelector('[data-factory-row] [data-crate="13070"]')).toBeNull();
    expect(container.querySelector('[data-factory-row] [data-crate="12621"]')).toBeNull();
    expect(beltFlowing({ ...snapshot, changes, transitions: [] }, "Server", 1, now)).toBe(false);
    const crate = container.querySelector<HTMLButtonElement>(`[data-crate="${shipped.number}"]`)!;
    await act(async () => { crate.click(); });
    expect(container.querySelector("dialog")?.textContent)
      .toContain("This change appears on the Website and Apps lines.");
  } finally {
    await act(async () => root.unmount());
    if (showModal) Object.defineProperty(HTMLDialogElement.prototype, "showModal", showModal);
    else Reflect.deleteProperty(HTMLDialogElement.prototype, "showModal");
  }
});

it("moves the checks conveyor while CI runs and pauses it on an old read", () => {
  const running = { ...snapshot, transitions: [] };
  expect(beltFlowing(running, "Server", 1, now)).toBe(true);
  expect(beltFlowing(running, "Apps", 1, now)).toBe(false);
  expect(beltFlowing(running, "Server", 1, "2026-11-18T18:16:00Z")).toBe(false);
  expect(beltFlowing({ ...running, changes: [] }, "Server", 1, now)).toBe(
    false,
  );
});

it("names the change waiting for inspection and uses a singular day", () => {
  expect(duration(24 * 60 * 60)).toBe("1 day");
  expect(
    stopText(
      {
        kind: "review-waiting",
        line: "Website",
        station: "Review",
        since: "2026-11-18T17:20:00Z",
        count: 1,
        level: "amber",
        number: 12998,
        waiting_since: "2026-11-18T17:20:00Z",
      },
      now,
    ),
  ).toBe("#12998 has waited 40 minutes for inspection.");
});

function floorReadingFetch(readFloor: typeof fetch): typeof fetch {
  return (address, options) => address === "/factory/reading"
    ? readFloor(address, options)
    : Promise.reject(new Error(`No fixture for ${address}`));
}

it("checks for a new floor every minute while the page is visible", async () => {
  watchMotion();
  const savedFetch = global.fetch;
  const readAt = "2026-11-18T18:01:00Z";
  const readFloor = jest.fn().mockResolvedValueOnce({
    ok: true,
    json: async () => ({
      data: snapshot, lastGoodAt: now, readAt, renderedAt: readAt,
      readFailed: false, buildCommit: null,
    }),
  }).mockRejectedValueOnce(new Error("Reading unavailable"));
  global.fetch = floorReadingFetch(readFloor);
  const container = document.createElement("div");
  const root = createRoot(container);
  try {
    await act(async () =>
      root.render(<FactoryFloor data={snapshot} lastGoodAt={now} renderedAt={now} />),
    );
    await act(async () => { jest.advanceTimersByTime(59_999); });
    expect(readFloor).toHaveBeenCalledTimes(0);
    await act(async () => { jest.advanceTimersByTime(1); });
    expect(readFloor).toHaveBeenCalledTimes(1);
    expect(readFloor).toHaveBeenCalledWith("/factory/reading", expect.objectContaining({ cache: "no-store" }));
    expect(container.querySelector("header")?.textContent).toContain("Read at 10:01 AM PT");

    await act(async () => { jest.advanceTimersByTime(60_000); });
    expect(container.querySelector('[data-factory][data-reader="behind"]')).toBeTruthy();
    expect(container.querySelectorAll("[data-bay]")).toHaveLength(18);
    expect(container.textContent).toContain("Last read 10:01 AM PT");
  } finally {
    await act(async () => root.unmount());
    global.fetch = savedFetch;
  }
});

it("keeps the displayed publication and skips a build reload when a poll returns an older floor", async () => {
  watchMotion();
  const previousFetch = global.fetch;
  const readAt = "2026-11-18T18:01:00Z";
  const older = { ...snapshot, generated_at: "2026-11-18T17:59:00Z", changes: [] };
  const readFloor = jest.fn().mockResolvedValue({
    ok: true,
    json: async () => ({
      data: older, lastGoodAt: older.generated_at, readAt, renderedAt: readAt,
      readFailed: false, buildCommit: "b".repeat(40),
    }),
  });
  global.fetch = floorReadingFetch(readFloor);
  const container = document.createElement("div");
  const root = createRoot(container);
  try {
    await act(async () => root.render(<FactoryFloor data={snapshot} lastGoodAt={now}
      readAt={now} renderedAt={now} buildCommit={"a".repeat(40)} />));
    await act(async () => { jest.advanceTimersByTime(60_000); });
    expect(readFloor).toHaveBeenCalledTimes(1);
    expect(container.querySelector('[data-crate="12998"]')).toBeTruthy();
    expect(container.querySelector("header")?.textContent).toContain("Read at 10:00 AM PT");
    expect(sessionStorage.getItem("factory-build-reload")).toBeNull();
  } finally {
    await act(async () => root.unmount());
    global.fetch = previousFetch;
    sessionStorage.removeItem("factory-build-reload");
  }
});

it("recovers the newer displayed floor when the reloaded page serves an older publication", async () => {
  watchMotion();
  const key = "factory-floor-before-reload";
  sessionStorage.setItem(key, JSON.stringify({ data: snapshot, readAt: now }));
  const older = { ...snapshot, generated_at: "2026-11-18T17:59:00Z", changes: [] };
  const readAt = "2026-11-18T18:01:00Z";
  const container = document.createElement("div");
  const root = createRoot(container);
  try {
    await act(async () => root.render(<FactoryFloor data={older} lastGoodAt={older.generated_at}
      readAt={readAt} renderedAt={readAt} />));
    expect(container.querySelector('[data-crate="12998"]')).toBeTruthy();
    expect(container.querySelector("header")?.textContent).toContain("Read at 10:00 AM PT");
    expect(sessionStorage.getItem(key)).toBeNull();
  } finally {
    await act(async () => root.unmount());
    sessionStorage.removeItem(key);
  }
});

it("reports a collector failure when the unchanged floor crosses the fifteen-minute grace", async () => {
  watchMotion();
  const savedFetch = global.fetch;
  const data = { ...snapshot, generated_at: "2026-11-18T17:46:30Z" };
  const firstRead = "2026-11-18T18:01:00Z";
  const secondRead = "2026-11-18T18:02:00Z";
  const response = (renderedAt: string, failed: boolean) => ({
    ok: true,
    json: async () => ({
      data,
      lastGoodAt: data.generated_at,
      readAt: renderedAt,
      renderedAt,
      readFailed: false,
      buildCommit: null,
      snapshotDigest: "unchanged",
      activity: { checkedAt: renderedAt, collector: { at: renderedAt, failed } },
    }),
  });
  const readFloor = jest.fn().mockResolvedValueOnce(response(firstRead, false))
    .mockResolvedValueOnce(response(secondRead, true));
  global.fetch = floorReadingFetch(readFloor);
  const container = document.createElement("div");
  const root = createRoot(container);
  try {
    await act(async () => root.render(<FactoryFloor data={data} lastGoodAt={data.generated_at} renderedAt={now} />));
    await act(async () => { jest.advanceTimersByTime(60_000); });
    expect(container.querySelector('[data-reading-state="current"]')).toBeTruthy();
    await act(async () => { jest.advanceTimersByTime(60_000); });
    expect(container.querySelector('[data-reading-state="failed"][data-motion="paused"]')).toBeTruthy();
    expect(container.querySelectorAll("[data-bay]")).toHaveLength(18);
    expect(document.title).toBe("Not updating. | The Factory");
  } finally {
    await act(async () => root.unmount());
    global.fetch = savedFetch;
  }
});

it("plays one event at a time in order, pauses and preserves the remaining delay", async () => {
  const events: FloorEvent[] = ["commit", "bot"].map((kind, index) => ({
    id: String(index),
    kind: kind === "commit" ? "commit" : "bot",
    number: 12998,
    line: "Server",
    builder: "B",
    station: kind === "commit" ? "Write" : "Review",
    at: now,
    observed_at: now,
  }));
  function Sample({ running }: { running: boolean }) {
    const current = useEventPlayer(now, events, running);
    return <span>{current?.event.kind ?? "quiet"}</span>;
  }
  const container = document.createElement("div");
  const root = createRoot(container);
  const draw = (running: boolean) => act(async () => root.render(<Sample running={running} />));
  const advance = (ms: number) => act(async () => { jest.advanceTimersByTime(ms); });
  try {
    await draw(true);
    await advance(0);
    expect(container.textContent).toBe("commit");
    await advance(10_000);
    await draw(false);
    await advance(180_000);
    expect(container.textContent).toBe("commit");
    await draw(true);
    await advance(139_999);
    expect(container.textContent).toBe("commit");
    await advance(1);
    expect(container.textContent).toBe("bot");
    await advance(1200);
    expect(container.textContent).toBe("quiet");
  } finally {
    await act(async () => root.unmount());
  }
});

it("plays the recording for 60 visible seconds and leaves the clock at the final read", async () => {
  const first = "2026-11-18T17:50:00Z";
  const archive = {
    date: "2026-11-18",
    through: now,
    events: [{
      id: "one", kind: "move", number: 12998, line: "Server", builder: "B",
      station: "Test", from: "Write", at: first, observed_at: now,
    }] satisfies FloorEvent[],
  };
  function Sample({ visible }: { visible: boolean }) {
    const history = useDayReplay(visible);
    return <button onClick={() => history.open(archive)}>{history.clock ?? "Replay"}</button>;
  }
  const container = document.createElement("div");
  const root = createRoot(container);
  const render = (visible: boolean) => act(async () => root.render(<Sample visible={visible} />));
  const advance = (ms: number) => act(async () => { jest.advanceTimersByTime(ms); });
  try {
    await render(true);
    await act(async () => { container.querySelector("button")!.click(); });
    await advance(10_000);
    await render(false);
    await advance(75_000);
    expect(container.textContent).toBe(first);
    await render(true);
    await advance(49_999);
    expect(container.textContent).toBe(first);
    await advance(1);
    expect(container.textContent).toBe(now);
  } finally {
    await act(async () => root.unmount());
  }
});

it("uses only published station transfers within the current Pacific day", () => {
  const transfer = { number: 12998, line: "Server", from: "Write", to: "Test" } as const;
  const reading = replayReading({
    ...snapshot,
    generated_at: "2026-11-20T08:10:00Z",
    changes: [],
    transitions: [
      { ...transfer, number: 12997, at: "2026-11-20T07:59:00Z" },
      { ...transfer, at: "2026-11-20T08:01:00Z" },
      { ...transfer, number: 12999, at: "2026-11-20T08:12:00Z" },
    ],
  }, "2026-11-20");
  expect(reading?.events).toEqual([
    expect.objectContaining({ number: 12998, builder: undefined, from: "Write", station: "Test" }),
  ]);
});

it("keeps earlier reads across a reload, deduplicates overlaps, and resets at Pacific midnight", async () => {
  const first = { number: 12998, line: "Server", from: "Write", to: "Test", at: now } as const;
  const later = { ...first, number: 12999, at: "2026-11-18T18:01:00Z" };
  function Browser({ current, day }: { current: FactoryData; day: string }) {
    const journal = useReplayJournal(current, day);
    return <output>{journal?.events.map((event) => event.number).join(",")}</output>;
  }
  const container = document.createElement("div");
  let root = createRoot(container);
  const paint = (current: FactoryData, day = "2026-11-18") =>
    act(async () => root.render(<Browser current={current} day={day} />));
  const storageKey = "factory-today-transfers-v1";
  localStorage.removeItem(storageKey);
  try {
    await paint({ ...snapshot, transitions: [first] });
    expect(container.textContent).toBe("12998");
    await paint({ ...snapshot, generated_at: later.at, transitions: [later, first] });
    expect(container.textContent).toBe("12998,12999");
    await act(async () => root.unmount());
    root = createRoot(container);
    await paint({ ...snapshot, generated_at: "2026-11-18T18:30:00Z", transitions: [] });
    expect(container.textContent).toBe("12998,12999");
    await paint({ ...snapshot, generated_at: "2026-11-19T08:01:00Z", transitions: [] }, "2026-11-19");
    expect(container.textContent).toBe("");
  } finally {
    await act(async () => root.unmount());
    localStorage.removeItem(storageKey);
  }
});

it("puts the same sourced hold on the stack light, bay, note and tab", async () => {
  watchMotion();
  const container = document.createElement("div");
  const root = createRoot(container);
  try {
    await act(async () =>
      root.render(
        <FactoryFloor data={snapshot} lastGoodAt={now} renderedAt={now} />,
      ),
    );
    const text = "Loading dock, Server: on hold since 9:20 AM PT after test_floor failed.";
    expect(container.querySelector('[data-verdict="red"] strong')?.textContent).toBe(text);
    expect(container.querySelector('[aria-label="Foreman’s note"] p')?.textContent).toMatch(new RegExp(`^${text}`));
    expect(container.querySelector('[data-line="Server"][data-bay="Merge line"]')?.getAttribute("data-alert")).toBe("red");
    expect(container.querySelectorAll('[data-alert="red"]')).toHaveLength(1);
    expect(document.title).toBe(`${text} | The Factory`);
  } finally {
    await act(async () => root.unmount());
  }
});

it("labels the TestFlight build with the Pacific time of the recorded post", async () => {
  watchMotion();
  const container = document.createElement("div");
  const root = createRoot(container);
  const postedAt = "2026-11-17T23:05:00Z";
  const data = {
    ...snapshot,
    signals: {
      ...snapshot.signals,
      testflight_post: { build: 5832, at: postedAt, commit: "a".repeat(40) },
    },
  };

  try {
    await act(async () =>
      root.render(<FactoryFloor data={data} lastGoodAt={now} renderedAt={now} />),
    );
    const postingTime = container.querySelector(`time[datetime="${postedAt}"]`);
    expect(postingTime?.parentElement?.textContent).toContain("TestFlight build 5832");
    expect(postingTime?.textContent).toBe("Posted Nov 17, 3:05 PM PT");
  } finally {
    await act(async () => root.unmount());
  }
});

it("uses amber for a missing reading or a stopped refresh and green only for a verified clear floor", () => {
  const clear = {
    ...snapshot,
    stops: [],
    signals: { tests: "passing", testflight: "success" },
  };
  expect(floorVerdict(clear, false, now)).toMatchObject({ level: "green", text: "All clear." });
  expect(floorVerdict(clear, true, now)).toMatchObject({ level: "amber", text: "Showing the last published floor." });
  expect(floorVerdict({ ...clear, stops: undefined }, false, now).level).toBe("amber");
  expect(floorVerdict({ ...clear, signals: { ...clear.signals, tests: "unknown" } }, false, now).level).toBe("amber");
  expect(floorVerdict(null, true, now).level).toBe("amber");
  expect(factoryTabTitle(floorVerdict(clear, false, now))).toBe("All clear. | The Factory");
});

it("marks a crowded bay after its recorded jam reaches 30 minutes", () => {
  const jam = {
    key: "crowd:Test",
    kind: "crowd",
    line: null,
    station: "Test",
    started_at: "2026-11-18T17:29:59Z",
    qualifies_at: "2026-11-18T17:59:59Z",
    ended_at: null,
    count: 11,
  } as const;
  const clear: FactoryData = {
    ...snapshot,
    changes: [
      ...Array.from({ length: 10 }, (_, index) => ({ ...base, number: base.number + index })),
      { ...base, line: "Website", number: base.number + 10 },
    ],
    stops: [],
    jams: [jam],
    signals: { tests: "passing", testflight: "success" },
  };
  expect(floorVerdict(clear, false, "2026-11-18T17:59:58Z").level).toBe("green");
  expect(floorVerdict(clear, false, now).bays).toEqual([
    { line: "Server", station: "Test", level: "amber", text: "Checks, Server: 10 changes are backed up here.", crowded: true },
  ]);
});

it("counts injury-free hours only over a complete reading", () => {
  const reading = {
    from: "2026-11-19T17:00:00Z",
    available: true,
    events: [
      { kind: "wrong-number" as const, number: 13112, at: "2026-11-19T19:00:00Z" },
      { kind: "switched-off" as const, number: 7024584672, at: "2026-11-19T22:00:00Z" },
    ],
  };
  expect(injuryHours(reading, "2026-11-19T23:30:00Z")).toEqual({
    current: 1, record: 3, last: reading.events[1],
  });
  expect(hours(1)).toBe("1 hour");
  expect(injuryHours({ ...reading, available: false }, now)).toBeNull();
});

it("times only complete Bench to Live trips and names the longest known wait", () => {
  const live: Change = { ...base, station: "Live", live_at: now };
  const complete = { ...live, bench_seen_at: "2026-11-18T17:45:00Z" };
  const waiting: Change = { ...base, station: "Review", station_since: "2026-11-18T17:50:00Z" };
  expect(clipboard(now, [live, complete], [waiting])).toEqual({
    benchMedian: 900, longest: { change: waiting, seconds: 600 },
  });
  expect(clipboard(now, [live], []).benchMedian).toBeNull();
});

it("leaves the previous snapshot's notes off the current floor", async () => {
  watchMotion();
  const container = document.createElement("div");
  const root = createRoot(container);
  const mismatched = {
    ...snapshot,
    notes: { ...snapshot.notes!, snapshot_at: base.last_activity },
  };
  try {
    await act(async () =>
      root.render(
        <FactoryFloor data={mismatched} lastGoodAt={now} renderedAt={now} />,
      ),
    );
    expect(container.textContent).not.toContain(snapshot.notes!.floor);
    expect(container.querySelector('[data-crate="12998"]')).not.toBeNull();
    await act(async () =>
      root.render(
        <FactoryFloor data={snapshot} lastGoodAt={now} renderedAt={now} />,
      ),
    );
    expect(container.textContent).toContain("Foreman’s note");
  } finally {
    await act(async () => root.unmount());
  }
});

it("keeps lane speech, its pose and the daily count readable with motion off", async () => {
  const reduce = watchMotion();
  reduce();
  const container = document.createElement("div");
  const root = createRoot(container);
  const data: FactoryData = {
    ...snapshot,
    speech: { B: { text: "#12998 is in checks.", mood: "working", source: "model" } },
    model_usage: { day: "2026-11-18", calls: 3 },
  };
  try {
    await act(async () => root.render(<FactoryFloor data={data} lastGoodAt={now} renderedAt={now} />));
    const builder = container.querySelector('[data-crew="B"]');
    expect(builder?.getAttribute("data-pose")).toBe("carrying");
    expect(builder?.querySelector('p[data-source="model"]')?.textContent).toBe("#12998 is in checks.");
    expect(container.textContent).toContain("3 of 200 model calls made today.");
    expect(container.querySelector("[data-factory]")?.getAttribute("data-motion")).toBe("paused");
  } finally {
    await act(async () => root.unmount());
  }
});

it("rotates one visible floor bubble between workers and holds it under reduced motion", async () => {
  const reduce = watchMotion();
  const container = document.createElement("div");
  const root = createRoot(container);
  const data: FactoryData = {
    ...snapshot,
    speech: {
      B: { text: "The scoreboard gets a fresh coat. #12998 is in checks.", mood: "working", source: "model" },
      S: { text: "The labels get a polish. #12999 is at the loading dock.", mood: "waiting", source: "model" },
    },
  };
  const bubbles = () => Array.from(container.querySelectorAll("[data-floor-speech]"));
  try {
    await act(async () => root.render(<FactoryFloor data={data} lastGoodAt={now} renderedAt={now} />));
    expect(bubbles()).toHaveLength(1);
    expect(bubbles()[0].getAttribute("data-floor-speech")).toBe("S");
    expect(bubbles()[0].textContent).toContain("The labels get a polish.");

    await act(async () => { jest.advanceTimersByTime(8_000); });
    expect(bubbles()).toHaveLength(1);
    expect(bubbles()[0].getAttribute("data-floor-speech")).toBe("B");
    expect(bubbles()[0].textContent).toContain("The scoreboard gets a fresh coat.");

    await act(async () => reduce());
    await act(async () => { jest.advanceTimersByTime(16_000); });
    expect(bubbles()).toHaveLength(1);
    expect(bubbles()[0].getAttribute("data-floor-speech")).toBe("B");
  } finally {
    await act(async () => root.unmount());
  }
});

it("ranks named builders by distinct delivered changes and keeps ties", () => {
  const delivery = (builder: Change["builder"], number: number) => ({ ...base, builder, number });
  const first = delivery("B", 13021);
  expect(builderOfDay([
    first, { ...first, line: "Website" }, delivery("B", 13022),
    delivery("D", 13023), delivery("D", 13024), delivery("E", 13025),
    delivery("Other", 13026), delivery("Other", 13027), delivery("Other", 13028),
  ])).toEqual({ builders: ["B", "D"], count: 2 });
  expect(builderOfDay([delivery("Other", 13026)])).toBeNull();
});

it("gives the leader sign more room on a monitor and uses the floor ink", () => {
  const css = postcss.parse(readFileSync(resolve(__dirname, "../../app/factory/factory.module.css"), "utf8"));
  const monitor = css.nodes.find((rule): rule is AtRule =>
    rule.type === "atrule" && rule.name === "media" &&
    rule.params === "(min-width: 1600px) and (min-height: 900px) and (orientation: landscape)",
  );
  const footer = monitor?.nodes?.find(rule => rule.type === "rule" && rule.selector === ".floorFooter");
  expect(footer?.type === "rule" && footer.some(node => node.type === "decl" && node.prop === "grid-template-columns" &&
    node.value === "minmax(0, 2fr) auto minmax(0, 3fr)",
  )).toBe(true);

  const signColors: string[] = [];
  css.walkRules(/\.builderDay\b/, rule => {
    if (rule.selector === ".builderDay svg") return;
    rule.walkDecls("color", declaration => { signColors.push(declaration.value); });
  });
  expect(signColors).toEqual(["var(--ink)"]);
});

it("keeps the last verified daily leader when the next snapshot is incomplete", async () => {
  watchMotion();
  const container = document.createElement("div");
  const root = createRoot(container);
  const live = snapshot.changes[3];
  const data = {
    ...snapshot,
    changes: [live, { ...live, line: "Website" as const }, {
      ...live, number: 13028, builder: "D" as const, live_at: "2026-11-18T07:59:00Z",
    }],
  };
  const sign = () => container.querySelector('[aria-label="Builder of the day"]')?.textContent;
  const key = "factory-builder-day-leader-v1";
  localStorage.removeItem(key);
  try {
    await act(async () => root.render(<FactoryFloor data={data} lastGoodAt={now} renderedAt={now} />));
    expect(sign()).toContain("Builder F · 1 change live");
    const incomplete = { ...data, changes: [], coverage: ["Server deployment could not be confirmed."] };
    await act(async () => root.render(<FactoryFloor data={incomplete} lastGoodAt={now} renderedAt={now} />));
    expect(sign()).toMatch(/Builder F · 1 change live · last known Nov 18 at .* PT/);
    expect(JSON.parse(localStorage.getItem(key)!)).toEqual({ at: data.generated_at, lanes: ["F"], count: 1 });
  } finally {
    await act(async () => root.unmount());
    localStorage.removeItem(key);
  }
});

it("keeps a followed crate flagged after a reload and shows its observed station times", async () => {
  watchMotion()();
  const container = document.createElement("div");
  let root = createRoot(container);
  const stubbed = ["showModal", "close"] as const;
  const original = stubbed.map((name) => Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, name));
  stubbed.forEach((name) => Object.defineProperty(HTMLDialogElement.prototype, name, {
    configurable: true,
    value(this: HTMLDialogElement) { this.open = name === "showModal"; },
  }));
  const key = "factory-followed-crates-v1";
  localStorage.removeItem(key);
  const button = (label: string) => Array.from(container.querySelectorAll("button")).find(
    (el) => el.textContent?.trim() === label || el.getAttribute("aria-label") === label,
  )!;
  const crate = (parent: ParentNode = container) => parent.querySelector<HTMLButtonElement>('[data-crate="12998"]')!;
  try {
    await act(async () => root.render(<FactoryFloor data={snapshot} lastGoodAt={now} renderedAt={now} />));
    await act(async () => crate().click());
    expect(container.querySelector("dialog")?.textContent).toContain("Station times are missing for this line.");
    await act(async () => button("Follow this crate").click());
    expect(crate().dataset.followed).toBe("true");
    expect(localStorage.getItem(key)).toBe("[12998]");
    await act(async () => root.unmount());
    root = createRoot(container);

    const moved: FactoryData = {
      ...snapshot,
      changes: [{ ...base, station: "Review", journey: [
        { station: "Test", first_seen_at: "2026-11-18T17:50:00Z", last_seen_at: "2026-11-18T17:55:00Z" },
        { station: "Review", first_seen_at: now },
      ] }],
    };
    await act(async () => root.render(<FactoryFloor data={moved} lastGoodAt={now} renderedAt={now} />));
    expect(crate().closest('[data-bay="Review"]')).not.toBeNull();
    expect(crate().dataset.followed).toBe("true");
    await act(async () => button("Followed crates 1").click());
    const dialog = container.querySelector("dialog")!;
    await act(async () => crate(dialog).click());
    expect(dialog.textContent).toContain("5 min between reads");
    expect(dialog.textContent).toContain("Inspection");
    await act(async () => button("Stop following").click());
    expect(localStorage.getItem(key)).toBe("[]");
    expect(crate().dataset.followed).toBeUndefined();
  } finally {
    await act(async () => root.unmount());
    localStorage.removeItem(key);
    stubbed.forEach((name, index) => {
      const descriptor = original[index];
      if (descriptor) Object.defineProperty(HTMLDialogElement.prototype, name, descriptor);
      else Reflect.deleteProperty(HTMLDialogElement.prototype, name);
    });
  }
});

it("keeps one mascot by the stack light and rests it after a quiet read", async () => {
  const reduce = watchMotion();
  const container = document.createElement("div");
  const root = createRoot(container);
  const clear: FactoryData = { ...snapshot, stops: [], signals: { tests: "passing", testflight: "success" } };
  const mascot = (level: string) => {
    const figures = container.querySelectorAll<HTMLElement>("[data-mascot-pose]");
    expect(figures).toHaveLength(1);
    expect(figures[0].dataset.mascot).toBe(level);
    expect(figures[0].closest("[data-verdict]")?.getAttribute("data-verdict")).toBe(level);
    return figures[0].dataset;
  };
  try {
    await act(async () => root.render(<FactoryFloor data={snapshot} lastGoodAt={now} renderedAt={now} />));
    expect(mascot("red").mascotPose).toBe("standing");
    expect(mascot("red").mascotMotion).toBeUndefined();
    await act(async () => reduce());
    await act(async () => { jest.advanceTimersByTime(16_000); });
    expect(mascot("red").mascotMotion).toBeUndefined();
    await act(async () => root.render(<FactoryFloor data={snapshot} readFailed lastGoodAt={now} renderedAt={now} />));
    expect(mascot("amber").mascotMotion).toBeUndefined();
    const quiet = {
      ...clear,
      changes: clear.changes.map(change => ({ ...change, last_activity: "2026-11-18T17:40:00Z" })),
    };
    await act(async () => root.render(<FactoryFloor data={quiet} lastGoodAt={now} renderedAt={now} />));
    expect(mascot("green").mascotPose).toBe("asleep");
  } finally {
    await act(async () => root.unmount());
  }
});

it("starts a real transfer when an open page receives a newer read", async () => {
  watchMotion();
  const container = document.createElement("div");
  const root = createRoot(container);
  const next = "2026-11-18T18:00:10Z";
  const selector = '[data-event-id^="transfer:"]';
  try {
    const before: FactoryData = { ...snapshot, transitions: [], changes: [{ ...base, station: "Write" }] };
    await act(async () => root.render(<FactoryFloor data={before} lastGoodAt={now} renderedAt={now} />));
    expect(container.querySelector(selector)).toBeNull();
    const after: FactoryData = {
      ...snapshot, generated_at: next,
      transitions: [{ number: 12998, line: "Server", from: "Write", to: "Test", at: next, observed_at: next }],
    };
    await act(async () => root.render(<FactoryFloor data={after} lastGoodAt={next} renderedAt={next} />));
    await act(async () => { jest.advanceTimersByTime(1); });
    const scene = container.querySelector<HTMLElement>(selector)!;
    expect(scene.textContent).toContain("#12998");
    expect(scene.closest('[data-crew-strip="Server"]')).not.toBeNull();
    expect(scene.closest("[data-bay]")).toBeNull();
    expect(scene.style.getPropertyValue("--event-length")).toBe("3000ms");
    expect(scene.querySelector("[data-floor-figure]")).not.toBeNull();
    expect(container.querySelector('[data-arriving="true"]')?.textContent).toContain("#12998");
    expect(container.querySelector('[data-mascot-action="pushing"]')?.textContent).toContain("#12998");
    expect(container.querySelectorAll("[data-mascot-pose]")).toHaveLength(1);
    await act(async () => { jest.advanceTimersByTime(1500); });
    expect(container.querySelector(selector)).not.toBeNull();
    await act(async () => { jest.advanceTimersByTime(1500); });
    expect(container.querySelector(selector)).toBeNull();
    expect(container.querySelector('[data-arriving="true"]')).toBeNull();
    expect(container.querySelector('[data-mascot-action="pushing"]')).toBeNull();
    await act(async () => root.render(<FactoryFloor data={after} lastGoodAt={next} renderedAt={next} />));
    await act(async () => { jest.advanceTimersByTime(1); });
    expect(container.querySelector(selector)).toBeNull();
  } finally {
    await act(async () => root.unmount());
  }
});

it("shows browser-only names as text across the floor and restores the defaults", async () => {
  watchMotion();
  const container = document.createElement("div");
  const root = createRoot(container);
  const storageKey = "factory-builder-names-v1";
  const name = "Rivet <em>crew</em>";
  localStorage.setItem(storageKey, JSON.stringify({
    B: name,
    F: "Weld",
    Fable: "Inspector",
    Other: "Wrong shelf",
  }));
  const data: FactoryData = {
    ...snapshot,
    speech: { B: { text: "#12998 is in checks.", mood: "working", source: "model" } },
  };

  try {
    await act(async () => root.render(
      <FactoryFloor data={data} lastGoodAt={now} renderedAt={now} />,
    ));
    expect(container.querySelector("[data-crew='B'] strong")?.textContent).toBe(name);
    expect(container.querySelector("[data-floor-speech='B'] strong")?.textContent).toBe(name);
    expect(container.querySelector("[data-crate='12998']")?.getAttribute("aria-label")).toContain(name);
    expect(container.querySelector("aside[aria-label='Builder of the day']")?.textContent).toContain("Weld");
    expect(container.textContent).toContain("Inspector");
    expect(container.textContent).not.toContain("Wrong shelf");
    expect(container.querySelector("em")).toBeNull();
    expect(container.querySelectorAll("input[type='text']")).toHaveLength(8);
    expect(container.querySelector("input")?.maxLength).toBe(24);

    const reset = Array.from(container.querySelectorAll("button")).find(
      button => button.textContent === "Reset names",
    );
    expect(reset).toBeDefined();
    await act(async () => reset?.click());
    expect(container.querySelector("[data-crew='B'] strong")?.textContent).toBe("Builder B");
    expect(container.querySelector("aside[aria-label='Builder of the day']")?.textContent).toContain("Builder F");
    expect(localStorage.getItem(storageKey)).toBeNull();
  } finally {
    localStorage.removeItem(storageKey);
    await act(async () => root.unmount());
  }
});

it.each([
  ["2026-11-20T13:59:00Z", "night"],
  ["2026-11-20T14:00:00Z", "day"],
  ["2026-11-21T01:59:00Z", "day"],
  ["2026-11-21T02:00:00Z", "night"],
  ["2026-07-01T13:00:00Z", "day"],
  ["2026-07-02T01:00:00Z", "night"],
])("sets the workshop light at %s to %s in Pacific time", (at, expected) => {
  expect(workshopLight(at)).toBe(expected);
});
