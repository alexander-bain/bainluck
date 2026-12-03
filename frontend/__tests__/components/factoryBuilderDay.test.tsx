import { renderToStaticMarkup } from "react-dom/server";
import BuilderDay, { buildBuilderDay, newestBuilderLeader } from "@/app/factory/BuilderDay";
import { defaultNames } from "@/app/factory/builderNames";
import type { Change } from "@/app/factory/types";

const at = "2026-12-02T18:35:00Z";

beforeAll(() => {
  jest.useFakeTimers().setSystemTime(new Date(at));
});

afterAll(() => {
  jest.useRealTimers();
});

const live: Change = {
  number: 14277, builder: "B", title: "Engineering title", station: "Live", line: "Server",
  side_track: false, unsure: false, reasons: [], timing: "reported",
  merged_at: "2026-12-02T18:00:00Z", live_at: "2026-12-02T18:09:00Z",
  last_activity: "2026-12-02T18:09:00Z", reader_summary: "Readers can see the count.",
};
const bench: Change = {
  ...live, station: "Write", number: 14279, reader_summary: "The moves list leaves out things that are already decided.",
  merged_at: null, live_at: null, timing: null,
};
const complete = buildBuilderDay([
  live,
  { ...live, line: "Website", live_at: "2026-12-02T18:25:00Z" },
  { ...live, number: 14276, live_at: "2026-12-02T16:00:00Z" },
  { ...live, number: 14190, live_at: "2026-12-02T07:59:00Z" },
  { ...live, builder: "S", number: 14275 },
  bench,
  { ...bench, number: 14295, parked: true, last_activity: at, reader_summary: "Parked work." },
], at);

test("ranks named builders by distinct releases today and shows the newest active bench change", () => {
  expect(complete.cards).toHaveLength(8);
  expect(complete.cards.slice(0, 2).map(card => [card.lane, card.shipped.length])).toEqual([["B", 2], ["S", 1]]);
  expect(complete.cards[0].shipped.map(change => change.live_at)).toEqual([
    "2026-12-02T18:25:00Z", "2026-12-02T16:00:00Z",
  ]);
  expect(complete.cards[0].bench?.number).toBe(14279);
  const markup = renderToStaticMarkup(<BuilderDay day={complete} names={defaultNames} current leader={complete.leader} />);
  expect(markup).toContain("Builder of the day");
  expect(markup).toContain("The moves list leaves out things that are already decided.");
  expect(markup).toContain("Readers can see the count.");
  expect(markup).toContain("/pull/14277");
  expect(markup).not.toContain("/pull/14190");
  expect(markup).not.toContain("Engineering title");
});

test("lists every delivery when all have descriptions", () => {
  const day = buildBuilderDay([
    live,
    { ...live, number: 14278, reader_summary: "Readers can see yesterday’s scores." },
  ], at);
  const markup = renderToStaticMarkup(<BuilderDay day={day} names={defaultNames} current />);
  expect(markup).toContain('/pull/14277">Readers can see the count.</a>');
  expect(markup).toContain('/pull/14278">Readers can see yesterday’s scores.</a>');
  expect(markup).not.toContain("with no description yet");
});

test("lists described deliveries and ends with one count for the rest", () => {
  const day = buildBuilderDay([
    live,
    { ...live, number: 14278, reader_summary: undefined },
    { ...live, number: 14280, reader_summary: undefined },
  ], at);
  const markup = renderToStaticMarkup(<BuilderDay day={day} names={defaultNames} current />);
  expect(markup).toContain('/pull/14277">Readers can see the count.</a>');
  expect(markup.match(/and 2 more with no description yet/g)).toHaveLength(1);
  expect(markup.indexOf("and 2 more with no description yet")).toBeGreaterThan(markup.indexOf("</ol>"));
  expect(markup).not.toContain("/pull/14278");
  expect(markup).not.toContain("/pull/14280");
});

test("shows only a count when no delivery has a description and keeps engineering copy out", () => {
  const day = buildBuilderDay([
    { ...live, reader_summary: undefined, live_today: { text: "A change to search." },
      title: "Build for speed/day-list in detail.tsx (#14001)" },
    { ...live, number: 14278, reader_summary: undefined },
    { ...bench, reader_summary: undefined, title: "Read #14279 (Call 80)" },
  ], at);
  const markup = renderToStaticMarkup(<BuilderDay day={day} names={defaultNames} current leader={day.leader} />);
  expect(markup).toContain("No description has been shared yet.");
  expect(markup.match(/2 changes with no description yet/g)).toHaveLength(1);
  expect(markup).toContain("The work on this bench hasn’t been described yet.");
  for (const internal of ["A change to", "speed/day-list", "detail.tsx", "Call 80", "#"]) {
    expect(markup).not.toContain(internal);
  }
  expect(markup).not.toContain("/pull/");
  expect(markup).not.toContain("<ol");
});

test("a stopped or partial reading keeps the last known leader and its Pacific time", () => {
  const partial = buildBuilderDay([{ ...live, builder: "S" }], "2026-12-02T19:05:00Z");
  const known = newestBuilderLeader(undefined, complete.leader);
  const markup = renderToStaticMarkup(<BuilderDay day={partial} names={defaultNames} current={false} leader={known} />);
  expect(markup).toContain("Builder B · 2 changes live · last known Dec 2 at 10:35 AM PT");
  expect(markup).not.toContain("Speed · 1 change live");
  const newDay = buildBuilderDay([], "2026-12-03T18:00:00Z");
  expect(newestBuilderLeader(newDay.leader, known)?.count).toBe(0);
});
