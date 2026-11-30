import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import FactoryFloor from "@/app/factory/FactoryFloor";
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
};

test("Live today uses the newest confirmed receipt for each change during the Pacific day", () => {
  const data: FactoryData = {
    schema_version: 1, generated_at: now, observed_since: change.merged_at!,
    changes: [
      change,
      { ...change, number: 14002, ship_summary: "Long names fit on phones.", live_at: "2026-12-01T07:58:00Z" },
      { ...change, line: "Website", live_at: "2026-11-30T19:15:00Z" },
      { ...change, number: 13999, live_at: "2026-11-30T07:59:00Z" },
      { ...change, number: 14003, station: "Ship", live_at: null },
    ],
    jams: [], coverage: [], signals: { tests: "passing", testflight: "success" },
  };
  const markup = renderToStaticMarkup(<FactoryFloor data={data} renderedAt={now} lastGoodAt={now} />);
  const section = markup.split('aria-labelledby="live-today-heading"')[1].split("</section>")[0];
  expect(section).toContain("Long names fit on phones.");
  expect(section).toContain("Chart changes for");
  expect(section).not.toContain("#13960");
  expect(section).not.toContain("/pull/13999");
  expect(section).not.toContain("/pull/14003");
  expect(section.match(/\/pull\/14001/g)).toHaveLength(1);
  expect(section.indexOf("/pull/14002")).toBeLessThan(section.indexOf("/pull/14001"));
  expect(section).toContain("11:58 PM");
  expect(section).toContain("11:15 AM");
  expect(section).toContain("Atlas");
});
