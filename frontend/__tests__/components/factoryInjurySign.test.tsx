import { renderToStaticMarkup } from "react-dom/server";
import InjurySign from "@/app/factory/InjurySign";
import type { InjuryClock } from "@/app/factory/types";

beforeAll(() => {
  jest.useFakeTimers().setSystemTime(new Date("2026-12-02T20:15:00Z"));
});

afterAll(() => {
  jest.useRealTimers();
});

const reading: InjuryClock = {
  from: "2026-11-19T22:00:00Z",
  available: true,
  open_reports: 1,
  events: [
    { kind: "wrong-number", number: 12658, at: "2026-12-02T18:13:01Z" },
    { kind: "switched-off", number: 701, at: "2026-12-02T19:55:00Z" },
  ],
};

test("shows the open count and label age separately from a later switch-off", () => {
  const html = renderToStaticMarkup(<InjurySign reading={reading} through="2026-12-02T20:15:00Z" />);
  expect(html).toContain("Hours without an injury</span><strong>2 hours</strong><small>1 wrong number being fixed</small>");
  expect(html).toContain("Under one hour since a feature was switched off");
});

test.each([
  [0, "No wrong numbers open"],
  [1, "1 wrong number being fixed"],
  [5, "5 wrong numbers being fixed"],
])("shows the ruled words for %i open and a label less than an hour old", (open_reports, count) => {
  const html = renderToStaticMarkup(
    <InjurySign reading={{ ...reading, open_reports }} through="2026-12-02T18:35:00Z" />,
  );
  expect(html).toContain(`Hours without an injury</span><strong>0 hours</strong><small>${count}</small>`);
});

test("shows the open count with no hour claim before the first label", () => {
  const html = renderToStaticMarkup(
    <InjurySign reading={{ ...reading, open_reports: 0, events: [] }} through="2026-12-02T18:35:00Z" />,
  );
  expect(html).toContain("Hours without an injury</span><small>No wrong numbers open</small>");
  expect(html).not.toContain("<strong>");
});

test("never uses an older title-based count or age as a label reading", () => {
  const html = renderToStaticMarkup(
    <InjurySign reading={{ ...reading, open_reports: undefined }} through="2026-12-02T20:15:00Z" />,
  );
  expect(html).toContain("Injury records are missing from this read.");
  expect(html).not.toContain("2 hours");
});
