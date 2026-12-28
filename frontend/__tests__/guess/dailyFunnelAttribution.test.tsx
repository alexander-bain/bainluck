/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import DailyFunnelUtmCard, {
  type DailyFunnelUtmData,
} from "@/components/admin/DailyFunnelUtmCard";
import {
  captureDailyFunnelAttribution,
  detectDeviceClass,
  parseDailyFunnelUtmFromSearch,
  recordDailyFunnelStep,
  resetDailyFunnelAttributionForTests,
  sanitizeUtmValue,
} from "@/lib/guess/dailyFunnelAttribution";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

const SAMPLE_DATA: DailyFunnelUtmData = {
  window_days: 7,
  start_day: "2024-06-04",
  end_day: "2024-06-10",
  summary_totals: {
    landing: 420,
    card_1_tap: 333,
    card_1: 298,
    card_5: 204,
    card_10: 156,
    card_15_finish: 121,
    board_posted: 64,
  },
  conversion_rates: {
    landing_to_card_1_tap: 79.3,
    landing_to_card_1: 71.0,
    card_1_to_card_5: 68.5,
    card_5_to_card_10: 76.5,
    card_10_to_finish: 77.6,
    finish_to_board: 52.9,
    landing_to_finish: 28.8,
    landing_to_board: 15.2,
  },
  rows: [
    {
      utm_source: "meta",
      utm_medium: "paid_social",
      utm_campaign: "winter_launch",
      utm_content: "video_a",
      device_class: "mobile",
      counts: {
        landing: 220,
        card_1: 154,
        card_5: 102,
        card_10: 76,
        card_15_finish: 58,
        board_posted: 29,
      },
      rates: {
        landing_to_card_1: 70.0,
        card_1_to_card_5: 66.2,
        card_5_to_card_10: 74.5,
        card_10_to_finish: 76.3,
        finish_to_board: 50.0,
        landing_to_finish: 26.4,
        landing_to_board: 13.2,
      },
    },
    {
      utm_source: "reddit",
      utm_medium: "paid_social",
      utm_campaign: "sports_feed",
      utm_content: "static_b",
      device_class: "desktop",
      counts: {
        landing: 130,
        card_1: 94,
        card_5: 68,
        card_10: 54,
        card_15_finish: 43,
        board_posted: 24,
      },
      rates: {
        landing_to_card_1: 72.3,
        card_1_to_card_5: 72.3,
        card_5_to_card_10: 79.4,
        card_10_to_finish: 79.6,
        finish_to_board: 55.8,
        landing_to_finish: 33.1,
        landing_to_board: 18.5,
      },
    },
    {
      utm_source: "direct",
      utm_medium: "none",
      utm_campaign: "none",
      utm_content: "none",
      device_class: "mobile",
      counts: {
        landing: 70,
        card_1: 50,
        card_5: 34,
        card_10: 26,
        card_15_finish: 20,
        board_posted: 11,
      },
      rates: {
        landing_to_card_1: 71.4,
        card_1_to_card_5: 68.0,
        card_5_to_card_10: 76.5,
        card_10_to_finish: 76.9,
        finish_to_board: 55.0,
        landing_to_finish: 28.6,
        landing_to_board: 15.7,
      },
    },
  ],
  by_day: [
    {
      day_pt: "2024-06-10",
      counts: {
        landing: 120,
        card_1: 88,
        card_5: 60,
        card_10: 45,
        card_15_finish: 36,
        board_posted: 19,
      },
      capped: false,
    },
    {
      day_pt: "2024-06-09",
      counts: {
        landing: 300,
        card_1: 210,
        card_5: 144,
        card_10: 111,
        card_15_finish: 85,
        board_posted: 45,
      },
      capped: false,
    },
  ],
  filters: {
    utm_sources: ["direct", "meta", "reddit"],
    utm_campaigns: ["sports_feed", "winter_launch"],
    device_classes: ["mobile", "desktop"],
  },
  capped_days: [],
  max_distinct_keys_per_day: 250,
};

describe("dailyFunnelAttribution (cookieless first-party)", () => {
  const origFetch = globalThis.fetch;

  beforeEach(() => {
    resetDailyFunnelAttributionForTests();
    globalThis.fetch = jest.fn().mockResolvedValue({ ok: true, status: 202 } as Response);
  });

  afterEach(() => {
    globalThis.fetch = origFetch;
    jest.restoreAllMocks();
  });

  test("parses and sanitizes UTM query params, collapsing invalid or untagged values", () => {
    expect(
      parseDailyFunnelUtmFromSearch(
        "?utm_source=Meta&utm_medium=Paid_Social&utm_campaign=Launch-1&utm_content=Ad_A",
      ),
    ).toEqual({
      utm_source: "meta",
      utm_medium: "paid_social",
      utm_campaign: "launch-1",
      utm_content: "ad_a",
    });
    expect(parseDailyFunnelUtmFromSearch("")).toEqual({
      utm_source: "direct",
      utm_medium: "none",
      utm_campaign: "none",
      utm_content: "none",
    });
    expect(sanitizeUtmValue("person@example.com", "direct")).toBe("direct");
    expect(sanitizeUtmValue("a".repeat(60), "none")).toBe("none");
    expect(sanitizeUtmValue("bad value", "none")).toBe("none");
  });

  test("uses coarse viewport width only for device class", () => {
    expect(detectDeviceClass(390)).toBe("mobile");
    expect(detectDeviceClass(820)).toBe("tablet");
    expect(detectDeviceClass(1280)).toBe("desktop");
    expect(detectDeviceClass(0)).toBe("unknown");
  });

  test("emits each step once per round in memory using keepalive + credentials omit with zero storage touches", () => {
    const lsSpy = jest.spyOn(Storage.prototype, "setItem");
    const lsGetSpy = jest.spyOn(Storage.prototype, "getItem");

    captureDailyFunnelAttribution(
      "?utm_source=reddit&utm_medium=paid_social&utm_campaign=sports_feed&utm_content=static_b",
    );
    expect(recordDailyFunnelStep("landing", { roundKey: "2024-06-10", viewportWidth: 390 })).toBe(true);
    expect(recordDailyFunnelStep("landing", { roundKey: "2024-06-10", viewportWidth: 390 })).toBe(false);
    expect(recordDailyFunnelStep("card_1_tap", { roundKey: "2024-06-10", viewportWidth: 390 })).toBe(true);
    expect(recordDailyFunnelStep("card_1", { roundKey: "2024-06-10", viewportWidth: 390 })).toBe(true);
    expect(recordDailyFunnelStep("card_5", { roundKey: "2024-06-10", viewportWidth: 390 })).toBe(true);
    expect(recordDailyFunnelStep("five_card_result", { roundKey: "2024-06-10", viewportWidth: 390 })).toBe(true);
    expect(recordDailyFunnelStep("five_card_share", { roundKey: "2024-06-10", viewportWidth: 390 })).toBe(true);
    expect(recordDailyFunnelStep("card_10", { roundKey: "2024-06-10", viewportWidth: 390 })).toBe(true);
    expect(recordDailyFunnelStep("card_15_finish", { roundKey: "2024-06-10", viewportWidth: 390 })).toBe(true);
    expect(recordDailyFunnelStep("board_posted", { roundKey: "2024-06-10", viewportWidth: 390 })).toBe(true);
    expect(recordDailyFunnelStep("board_posted", { roundKey: "2024-06-10", viewportWidth: 390 })).toBe(false);

    expect(globalThis.fetch).toHaveBeenCalledTimes(9);
    const [url, init] = jest.mocked(globalThis.fetch).mock.calls[0];
    expect(String(url)).toContain("/api/guess/funnel/event");
    expect(init?.keepalive).toBe(true);
    expect(init?.credentials).toBe("omit");
    expect(JSON.parse(String(init?.body))).toEqual({
      step: "landing",
      utm_source: "reddit",
      utm_medium: "paid_social",
      utm_campaign: "sports_feed",
      utm_content: "static_b",
      device_class: "mobile",
    });

    expect(lsSpy).not.toHaveBeenCalled();
    expect(lsGetSpy).not.toHaveBeenCalled();
  });

  test("swallows fetch failures without throwing so gameplay latency stays unaffected", () => {
    globalThis.fetch = jest.fn().mockImplementation(() => {
      throw new Error("network down");
    });
    expect(() =>
      recordDailyFunnelStep("landing", { roundKey: "2024-06-10", search: "?utm_source=meta" }),
    ).not.toThrow();
  });
});

describe("DailyFunnelUtmCard", () => {
  let host: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    host = document.body.appendChild(document.createElement("div"));
    root = createRoot(host);
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    host.remove();
  });

  test("renders summary steps, conversion percentages, and meta/reddit/direct campaign rows", async () => {
    const onSource = jest.fn();
    const onDays = jest.fn();
    await act(async () => {
      root.render(
        <DailyFunnelUtmCard
          data={SAMPLE_DATA}
          loading={false}
          error={undefined}
          days={7}
          onDaysChange={onDays}
          utmSource=""
          onUtmSourceChange={onSource}
          utmCampaign=""
          onUtmCampaignChange={jest.fn()}
          deviceClass=""
          onDeviceClassChange={jest.fn()}
        />,
      );
    });

    const text = host.textContent ?? "";
    expect(text).toContain("Daily Challenge Funnel (Cookieless UTM)");
    expect(text).toContain("meta");
    expect(text).toContain("reddit");
    expect(text).toContain("direct");
    expect(text).toContain("winter_launch");
    expect(text).toContain("sports_feed");
    expect(host.querySelector('[data-testid="daily-funnel-step-card_1_tap"]')?.textContent).toContain("33379.3%");
    // Rows from a server without the tap step still render.
    expect(host.querySelector("tbody tr")?.textContent).toContain("2200154");
    expect(text).toContain("71.0%");
    expect(text).toContain("28.8%");
    expect(text).toContain("15.2%");
    expect(text).toContain("Step ratios compare event totals, not unique visitors");
    expect(text).toContain("2024-06-10");
    expect(text).toContain("420");
    expect(text).toContain("64");
  });

  test("renders honest error state without showing stale or zero counts on non-200 failure", async () => {
    await act(async () => {
      root.render(
        <DailyFunnelUtmCard
          data={SAMPLE_DATA}
          loading={false}
          error={new Error("HTTP 503: Daily funnel storage is temporarily unavailable.")}
          days={7}
          onDaysChange={jest.fn()}
          utmSource=""
          onUtmSourceChange={jest.fn()}
          utmCampaign=""
          onUtmCampaignChange={jest.fn()}
          deviceClass=""
          onDeviceClassChange={jest.fn()}
        />,
      );
    });

    const alert = host.querySelector('[role="alert"]');
    expect(alert?.textContent).toContain("Could not load cookieless Daily funnel");
    expect(alert?.textContent).toContain("503");
    expect(host.querySelector('[data-testid="daily-funnel-step-landing"]')).toBeNull();
  });
});

describe("board_posted restoration guard (#16804)", () => {
  test("useDailyGame emits board_posted only on a newly successful post, never on saveStatus restoration", () => {
    const fs = require("node:fs") as typeof import("node:fs");
    const path = require("node:path") as typeof import("node:path");
    const source = fs.readFileSync(
      path.join(__dirname, "../../app/guess/useDailyGame.ts"),
      "utf8",
    );
    const boardPostedCalls = source.match(/recordDailyFunnelStep\("board_posted"/g) ?? [];
    expect(boardPostedCalls).toHaveLength(1);
    expect(source).not.toContain("prevSaveStatusRef");
    // Ensure the single call sits inside the submit completion path alongside setPublicRefreshTick.
    expect(source).toMatch(
      /setSaveStatus\("saved"\);\s+if \(!isLegacyPack && isTodayRef\.current\) \{\s+recordDailyFunnelStep\("board_posted", \{ roundKey: pack\.id \}\);\s+\}\s+setPublicRefreshTick/,
    );
  });
});
