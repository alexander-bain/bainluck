import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import FactoryFloor from "@/app/factory/FactoryFloor";
import LiveToday from "@/app/factory/LiveToday";
import { defaultNames } from "@/app/factory/builderNames";
import nov30 from "../../../scripts/factory/tests/fixtures/nov30-live-today.json";
import type { Change, FactoryData } from "@/app/factory/types";

jest.mock("@/hooks/usePageTracking", () => ({ usePageTracking: jest.fn() }));
jest.mock("@/hooks/useScrollDepth", () => ({ useScrollDepth: jest.fn() }));
jest.mock("@/hooks/useEngagementTime", () => ({ useEngagementTime: jest.fn() }));

const now = "2026-12-01T07:59:00Z";
const change: Change = {
  number: 14001, builder: "D", title: "Chart changes for #13960",
  line: "Server", station: "Live", merged_at: "2026-11-30T18:00:00Z",
  live_at: "2026-11-30T18:05:00Z", last_activity: "2026-11-30T18:05:00Z",
  side_track: false, unsure: false, reasons: [], timing: "reported",
  live_today: { text: "The chart is easier to read." },
};

test("keeps the 140-character limit and links the number at the end", () => {
  const sentence = "You can now read the chart at a glance.";
  const tooLong = "A very long sentence ".repeat(8).trim();
  const html = renderToStaticMarkup(
    <LiveToday shipped={[
      { ...change, live_today: { text: sentence } },
      { ...change, number: 14002, live_today: { text: tooLong } },
    ]} names={defaultNames} />,
  );
  expect(html).toContain(`${sentence} <a href="https://github.com/alexander-bain/bainluck/pull/14001">#14001</a>`);
  expect(html).not.toContain(tooLong);
  expect(html).not.toContain("/pull/14002");
});

test("Live today uses the newest confirmed receipt for each change during the Pacific day", () => {
  const data: FactoryData = {
    schema_version: 1, generated_at: now, observed_since: change.merged_at!,
    changes: [
      change,
      { ...change, number: 14002, live_today: { text: "Long names fit on phones." }, live_at: "2026-12-01T07:58:00Z" },
      { ...change, line: "Website", live_at: "2026-11-30T19:15:00Z" },
      { ...change, number: 13999, live_at: "2026-11-30T07:59:00Z" },
      { ...change, number: 14003, station: "Ship", live_at: null },
    ],
    jams: [], coverage: [], signals: { tests: "passing", testflight: "success" },
  };
  const markup = renderToStaticMarkup(<FactoryFloor data={data} renderedAt={now} lastGoodAt={now} />);
  const section = markup.split('aria-labelledby="live-today-heading"')[1].split("</section>")[0];
  expect(section).toContain("Long names fit on phones.");
  expect(section).toContain("The chart is easier to read.");
  expect(section).not.toContain("#13960");
  expect(section).not.toContain("/pull/13999");
  expect(section).not.toContain("/pull/14003");
  expect(section.match(/\/pull\/14001/g)).toHaveLength(1);
  expect(section.indexOf("/pull/14002")).toBeLessThan(section.indexOf("/pull/14001"));
  expect(section).toContain("11:58 PM");
  expect(section).toContain("11:15 AM");
  expect(section).toContain("Atlas");
});

test("the actual day's list shows six rows and one disclosure for the rest", () => {
  const hidden = new Set([14015, 14016, 14024, 14027]);
  const data: FactoryData = {
    schema_version: 1,
    generated_at: nov30.generated_at,
    observed_since: nov30.observed_since,
    changes: (nov30.changes as Change[]).map(change => ({
      ...change,
      live_today: hidden.has(change.number) ? undefined
        : change.number === 14029 ? {
          text: "Live, but it did not fix the problem",
          result: { issue: 13580, comment: 7288391197 },
        } : { text: "A change to Bain Luck." },
    })),
    jams: [], coverage: [], signals: { tests: "passing", testflight: "success" },
  };
  const markup = renderToStaticMarkup(<FactoryFloor data={data} renderedAt={data.generated_at} lastGoodAt={data.generated_at} />);
  const section = markup.split('aria-labelledby="live-today-heading"')[1].split("</section>")[0];
  const [first, earlier] = section.split("<details");
  expect(first.match(/\/pull\//g)).toHaveLength(6);
  expect(earlier.match(/\/pull\//g)).toHaveLength(8);
  expect(section.match(/<details/g)).toHaveLength(1);
  expect(earlier).not.toMatch(/^[^>]*\bopen=/);
  expect(first).toContain('href="https://github.com/alexander-bain/bainluck/issues/13580#issuecomment-7288391197">Live, but it did not fix the problem</a>');
  for (const number of hidden) expect(section).not.toContain("/pull/" + number);
});
