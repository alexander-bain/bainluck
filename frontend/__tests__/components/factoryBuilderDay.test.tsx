import { renderToStaticMarkup } from "react-dom/server";
import BuilderDay, { buildBuilderDay, newestBuilderLeader } from "@/app/factory/BuilderDay";
import { defaultNames } from "@/app/factory/builderNames";
import type { Change } from "@/app/factory/types";

const at = "2026-12-02T18:35:00Z";
const live: Change = {
  number: 14277, builder: "B", title: "Engineering title", station: "Live", line: "Server",
  side_track: false, unsure: false, reasons: [], timing: "reported",
  merged_at: "2026-12-02T18:00:00Z", live_at: "2026-12-02T18:09:00Z",
  last_activity: "2026-12-02T18:09:00Z", reader_summary: "Readers can see the count.",
};
const bench: Change = {
  ...live, station: "Write", number: 14279, reader_summary: "A change to the moves list.",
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
  expect(markup).toContain("A change to the moves list.");
  expect(markup).toContain("Readers can see the count.");
  expect(markup).toContain("/pull/14277");
  expect(markup).not.toContain("/pull/14190");
  expect(markup).not.toContain("Engineering title");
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
