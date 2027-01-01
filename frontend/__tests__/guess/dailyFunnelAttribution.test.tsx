/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import DailyFunnelUtmCard, {
  type DailyFunnelUtmData,
} from "@/components/admin/DailyFunnelUtmCard";
import {
  captureDailyFunnelAttribution,
  dailyFunnelStepCounted,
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
    card_2: 194,
    card_5: 156,
    card_10: 132,
    card_15_finish: 121,
    board_posted: 64,
    share: 82,
  },
  conversion_rates: {
    landing_to_card_1_tap: 79.3,
    landing_to_card_1: 71.0,
    card_1_to_card_2: 65.1,
    card_2_to_card_5: 80.4,
    card_1_to_card_5: 52.3,
    card_5_to_card_10: 84.6,
    card_10_to_finish: 91.7,
    finish_to_board: 52.9,
    finish_to_share: 67.8,
    landing_to_finish: 28.8,
    landing_to_board: 15.2,
    landing_to_share: 19.5,
  },
  per_card_dropoff: {
    steps: ["card_1", "card_2", "card_5", "card_10", "card_15_finish", "share"],
    transitions: [
      {
        from_step: "card_1",
        to_step: "card_2",
        from_count: 298,
        to_count: 194,
        drop_count: 104,
        retain_pct: 65.1,
        drop_pct: 34.9,
      },
      {
        from_step: "card_2",
        to_step: "card_5",
        from_count: 194,
        to_count: 156,
        drop_count: 38,
        retain_pct: 80.4,
        drop_pct: 19.6,
      },
      {
        from_step: "card_5",
        to_step: "card_10",
        from_count: 156,
        to_count: 132,
        drop_count: 24,
        retain_pct: 84.6,
        drop_pct: 15.4,
      },
      {
        from_step: "card_10",
        to_step: "card_15_finish",
        from_count: 132,
        to_count: 121,
        drop_count: 11,
        retain_pct: 91.7,
        drop_pct: 8.3,
      },
      {
        from_step: "card_15_finish",
        to_step: "share",
        from_count: 121,
        to_count: 82,
        drop_count: 39,
        retain_pct: 67.8,
        drop_pct: 32.2,
      },
    ],
    biggest_drop: {
      from_step: "card_1",
      to_step: "card_2",
      from_count: 298,
      to_count: 194,
      drop_count: 104,
      retain_pct: 65.1,
      drop_pct: 34.9,
    },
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
    expect(recordDailyFunnelStep("card_2", { roundKey: "2024-06-10", viewportWidth: 390 })).toBe(true);
    expect(recordDailyFunnelStep("card_2", { roundKey: "2024-06-10", viewportWidth: 390 })).toBe(false);
    expect(recordDailyFunnelStep("card_3", { roundKey: "2024-06-10", viewportWidth: 390 })).toBe(true);
    expect(recordDailyFunnelStep("card_4", { roundKey: "2024-06-10", viewportWidth: 390 })).toBe(true);
    expect(recordDailyFunnelStep("card_5", { roundKey: "2024-06-10", viewportWidth: 390 })).toBe(true);
    expect(recordDailyFunnelStep("five_card_result", { roundKey: "2024-06-10", viewportWidth: 390 })).toBe(true);
    expect(recordDailyFunnelStep("five_card_share", { roundKey: "2024-06-10", viewportWidth: 390 })).toBe(true);
    expect(recordDailyFunnelStep("card_10", { roundKey: "2024-06-10", viewportWidth: 390 })).toBe(true);
    expect(recordDailyFunnelStep("card_15_finish", { roundKey: "2024-06-10", viewportWidth: 390 })).toBe(true);
    expect(recordDailyFunnelStep("board_posted", { roundKey: "2024-06-10", viewportWidth: 390 })).toBe(true);
    expect(recordDailyFunnelStep("board_posted", { roundKey: "2024-06-10", viewportWidth: 390 })).toBe(false);
    expect(recordDailyFunnelStep("share", { roundKey: "2024-06-10", viewportWidth: 390 })).toBe(true);
    expect(recordDailyFunnelStep("share", { roundKey: "2024-06-10", viewportWidth: 390 })).toBe(false);

    expect(globalThis.fetch).toHaveBeenCalledTimes(13);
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

  test.each([
    ["390 -> 768 after card 1", 390, 768, 1],
    ["390 -> 844 after card 1", 390, 844, 1],
    ["390 -> 844 after card 2", 390, 844, 2],
  ])("pins the initial device_class across mid-game phone rotation (%s) (#15273)", (_label, startWidth, rotatedWidth, rotateAfter) => {
    const search = "?utm_source=meta&utm_medium=paid_social&utm_campaign=rotate_test&utm_content=ad_a";
    captureDailyFunnelAttribution(search, startWidth);

    const steps = [
      "landing",
      "card_1_tap",
      "card_1",
      "card_2",
      "card_3",
      "card_4",
      "card_5",
      "five_card_result",
      "five_card_share",
      "card_10",
      "card_15_finish",
      "board_posted",
      "share",
    ] as const;

    for (const step of steps) {
      const cardNum =
        step === "card_1" ? 1 : step === "card_2" ? 2 : step === "card_3" ? 3 : step === "card_4" ? 4 : step === "card_5" ? 5 : 99;
      const width = cardNum > rotateAfter ? rotatedWidth : startWidth;
      expect(recordDailyFunnelStep(step, { roundKey: "2024-07-10", viewportWidth: width })).toBe(true);
    }

    const payloads = jest.mocked(globalThis.fetch).mock.calls.map(([, init]) =>
      JSON.parse(String(init?.body)),
    );
    expect(payloads).toHaveLength(steps.length);
    expect(new Set(payloads.map((p) => p.device_class))).toEqual(new Set(["mobile"]));
    expect(new Set(payloads.map((p) => p.utm_content))).toEqual(new Set(["ad_a"]));

    // Repeating the same ad tag after rotation still keeps mobile pinned.
    expect(recordDailyFunnelStep("question_share", { roundKey: "2024-07-10", search, viewportWidth: rotatedWidth })).toBe(true);
    const lastPayload = JSON.parse(String(jest.mocked(globalThis.fetch).mock.calls.at(-1)?.[1]?.body));
    expect(lastPayload.device_class).toBe("mobile");
  });

  test("lets a genuinely new visit and a distinct ad tag take their own device_class (#15273)", () => {
    captureDailyFunnelAttribution(
      "?utm_source=meta&utm_medium=paid_social&utm_campaign=c1&utm_content=ad_a",
      390,
    );
    recordDailyFunnelStep("landing", { roundKey: "2024-07-10", viewportWidth: 390 });
    recordDailyFunnelStep("card_1", { roundKey: "2024-07-10", viewportWidth: 844 });

    // Distinct ad tag in the same session separates attribution and takes its own device class.
    recordDailyFunnelStep("landing", {
      roundKey: "2024-07-11",
      search: "?utm_source=reddit&utm_medium=paid_social&utm_campaign=c2&utm_content=ad_b",
      viewportWidth: 844,
    });

    // Fresh page reload clears in-memory state so a new tablet visit records tablet.
    resetDailyFunnelAttributionForTests();
    recordDailyFunnelStep("landing", {
      roundKey: "2024-07-12",
      search: "?utm_source=meta&utm_medium=paid_social&utm_campaign=c1&utm_content=ad_a",
      viewportWidth: 844,
    });

    const payloads = jest.mocked(globalThis.fetch).mock.calls.map(([, init]) =>
      JSON.parse(String(init?.body)),
    );
    expect(payloads.map((p) => [p.utm_source, p.utm_content, p.device_class])).toEqual([
      ["meta", "ad_a", "mobile"],
      ["meta", "ad_a", "mobile"],
      ["reddit", "ad_b", "tablet"],
      ["meta", "ad_a", "tablet"],
    ]);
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
    // Rows from a server without the tap/card_2/share steps still render.
    expect(host.querySelector("tbody tr")?.textContent).toContain("22001540");
    expect(host.querySelector('[data-testid="daily-funnel-step-card_2"]')?.textContent).toContain("19465.1%");
    expect(host.querySelector('[data-testid="daily-funnel-step-share"]')?.textContent).toContain("8267.8%");
    expect(host.querySelector('[data-testid="daily-funnel-biggest-drop"]')?.textContent).toContain(
      "Biggest drop-off: Card 1 → Card 2 · -34.9% (104 dropped)",
    );
    expect(
      host.querySelector('[data-testid="daily-funnel-dropoff-card_1-to-card_2"]')?.textContent,
    ).toContain("Biggest");
    expect(text).toContain("71.0%");
    expect(text).toContain("28.8%");
    expect(text).toContain("15.2%");
    expect(text).toContain("19.5%");
    expect(text).toContain("Step ratios compare event totals, not unique visitors");
    expect(text).toContain("2024-06-10");
    expect(text).toContain("420");
    expect(text).toContain("64");
  });

  test("falls back cleanly to local drop-off calculation and handles zero denominators", async () => {
    const emptyData: DailyFunnelUtmData = {
      ...SAMPLE_DATA,
      summary_totals: {
        landing: 0,
        card_1_tap: 0,
        card_1: 0,
        card_2: 0,
        card_5: 0,
        card_10: 0,
        card_15_finish: 0,
        board_posted: 0,
        share: 0,
      },
      conversion_rates: {
        landing_to_card_1_tap: null,
        landing_to_card_1: null,
        card_1_to_card_2: null,
        card_2_to_card_5: null,
        card_1_to_card_5: null,
        card_5_to_card_10: null,
        card_10_to_finish: null,
        finish_to_board: null,
        finish_to_share: null,
        landing_to_finish: null,
        landing_to_board: null,
        landing_to_share: null,
      },
      per_card_dropoff: undefined,
      rows: [],
      by_day: [],
    };
    await act(async () => {
      root.render(
        <DailyFunnelUtmCard
          data={emptyData}
          loading={false}
          error={undefined}
          days={1}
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

    expect(host.querySelector('[data-testid="daily-funnel-biggest-drop"]')?.textContent).toContain(
      "No measured drop-off yet",
    );
    expect(host.querySelector('[data-testid="daily-funnel-unmeasured-warning"]')).toBeNull();
  });

  test("mixed period (1 measured day + 6 pre-tracking days) keeps warning visible and picks C2→C5 on 390px layout", async () => {
    const oldServerMixedData: DailyFunnelUtmData = {
      ...SAMPLE_DATA,
      window_days: 7,
      start_day: "2024-06-04",
      end_day: "2024-06-10",
      // Raw 7-day totals (both card_2 and share > 0!)
      summary_totals: {
        landing: 840,
        card_1_tap: 770,
        card_1: 700,
        card_2: 90,
        card_5: 525,
        card_10: 160,
        card_15_finish: 144,
        board_posted: 72,
        share: 28,
      },
      conversion_rates: {
        landing_to_card_1_tap: 91.7,
        landing_to_card_1: 83.3,
        card_1_to_card_2: 90.0,
        card_2_to_card_5: 50.0,
        card_1_to_card_5: 75.0,
        card_5_to_card_10: 30.5,
        card_10_to_finish: 90.0,
        finish_to_board: 50.0,
        finish_to_share: 77.8,
        landing_to_finish: 17.1,
        landing_to_board: 8.6,
        landing_to_share: 23.3,
      },
      // Simulate an older server omitting per_card_dropoff so the local fallback must use by_day.
      per_card_dropoff: undefined,
      by_day: [
        {
          day_pt: "2024-06-10",
          counts: {
            landing: 120,
            card_1_tap: 110,
            card_1: 100,
            card_2: 90,
            card_5: 45,
            card_10: 40,
            card_15_finish: 36,
            board_posted: 18,
            share: 28,
          },
          capped: false,
        },
        ...[9, 8, 7, 6, 5, 4].map((d) => ({
          day_pt: `2024-06-0${d}`,
          counts: {
            landing: 120,
            card_1_tap: 110,
            card_1: 100,
            card_5: 80,
            card_10: 20,
            card_15_finish: 18,
            board_posted: 9,
          },
          capped: false,
        })),
      ],
    };

    Object.defineProperty(window, "innerWidth", { configurable: true, value: 390 });
    await act(async () => {
      root.render(
        <DailyFunnelUtmCard
          data={oldServerMixedData}
          loading={false}
          error={undefined}
          days={7}
          onDaysChange={jest.fn()}
          utmSource="meta"
          onUtmSourceChange={jest.fn()}
          utmCampaign=""
          onUtmCampaignChange={jest.fn()}
          deviceClass=""
          onDeviceClassChange={jest.fn()}
        />,
      );
    });

    // Raw 7-day totals remain visible.
    expect(host.querySelector('[data-testid="daily-funnel-step-card_1"]')?.textContent).toContain("700");
    expect(host.querySelector('[data-testid="daily-funnel-step-card_2"]')?.textContent).toContain("90");
    expect(host.querySelector('[data-testid="daily-funnel-step-share"]')?.textContent).toContain("28");

    // Priority ranking matches the 1 measured day (C2 → C5 -50.0%, NOT C1 → C2).
    expect(host.querySelector('[data-testid="daily-funnel-biggest-drop"]')?.textContent).toContain(
      "Biggest drop-off: Card 2 → Card 5 · -50.0% (45 dropped)",
    );
    expect(
      host.querySelector('[data-testid="daily-funnel-dropoff-card_2-to-card_5"]')?.textContent,
    ).toContain("Biggest");
    // Warning stays visible even though both card_2 (90) and share (28) are positive!
    const warning = host.querySelector('[data-testid="daily-funnel-unmeasured-warning"]');
    expect(warning?.textContent).toContain("6 earlier days lack Card 2 or Share tracking");
    expect(warning?.textContent).toContain("comparing 1 measured day");
  });

  test("old response omitting card_2/share marks those pairs Pre-tracking and excludes them from ranking", async () => {
    const oldApiData: DailyFunnelUtmData = {
      ...SAMPLE_DATA,
      summary_totals: {
        landing: 100,
        card_1: 80,
        card_5: 60,
        card_10: 30,
        card_15_finish: 27,
        board_posted: 12,
      },
      per_card_dropoff: undefined,
      by_day: [
        {
          day_pt: "2024-06-10",
          counts: {
            landing: 100,
            card_1: 80,
            card_5: 60,
            card_10: 30,
            card_15_finish: 27,
            board_posted: 12,
          },
          capped: false,
        },
      ],
    };

    await act(async () => {
      root.render(
        <DailyFunnelUtmCard
          data={oldApiData}
          loading={false}
          error={undefined}
          days={1}
          onDaysChange={jest.fn()}
          utmSource="meta"
          onUtmSourceChange={jest.fn()}
          utmCampaign=""
          onUtmCampaignChange={jest.fn()}
          deviceClass=""
          onDeviceClassChange={jest.fn()}
        />,
      );
    });

    expect(
      host.querySelector('[data-testid="daily-funnel-dropoff-card_1-to-card_2"]')?.textContent,
    ).toContain("Pre-tracking");
    expect(
      host.querySelector('[data-testid="daily-funnel-dropoff-card_1-to-card_2"]')?.textContent,
    ).toContain("Excluded from ranking");
    expect(
      host.querySelector('[data-testid="daily-funnel-dropoff-card_15_finish-to-share"]')?.textContent,
    ).toContain("Pre-tracking");
    expect(host.querySelector('[data-testid="daily-funnel-biggest-drop"]')?.textContent).toContain(
      "Biggest drop-off: Card 5 → Card 10 · -50.0% (30 dropped)",
    );
    expect(host.querySelector('[data-testid="daily-funnel-unmeasured-warning"]')).not.toBeNull();
  });

  test("measured zero on a tracked day renders as a real -100.0% drop with no pre-tracking warning", async () => {
    const measuredZeroData: DailyFunnelUtmData = {
      ...SAMPLE_DATA,
      window_days: 1,
      summary_totals: {
        landing: 60,
        card_1_tap: 55,
        card_1: 50,
        card_2: 40,
        card_5: 35,
        card_10: 30,
        card_15_finish: 25,
        board_posted: 10,
        share: 0,
      },
      conversion_rates: {
        landing_to_card_1_tap: 91.7,
        landing_to_card_1: 83.3,
        card_1_to_card_2: 80.0,
        card_2_to_card_5: 87.5,
        card_1_to_card_5: 70.0,
        card_5_to_card_10: 85.7,
        card_10_to_finish: 83.3,
        finish_to_board: 40.0,
        finish_to_share: 0.0,
        landing_to_finish: 41.7,
        landing_to_board: 16.7,
        landing_to_share: 0.0,
      },
      per_card_dropoff: undefined,
      by_day: [
        {
          day_pt: "2024-06-10",
          counts: {
            landing: 60,
            card_1_tap: 55,
            card_1: 50,
            card_2: 40,
            card_5: 35,
            card_10: 30,
            card_15_finish: 25,
            board_posted: 10,
            share: 0,
          },
          tracked_steps: [
            "landing",
            "card_1_tap",
            "card_1",
            "card_2",
            "card_5",
            "card_10",
            "card_15_finish",
            "board_posted",
            "share",
          ],
          capped: false,
        },
      ],
    };

    Object.defineProperty(window, "innerWidth", { configurable: true, value: 390 });
    await act(async () => {
      root.render(
        <DailyFunnelUtmCard
          data={measuredZeroData}
          loading={false}
          error={undefined}
          days={1}
          onDaysChange={jest.fn()}
          utmSource="meta"
          onUtmSourceChange={jest.fn()}
          utmCampaign=""
          onUtmCampaignChange={jest.fn()}
          deviceClass=""
          onDeviceClassChange={jest.fn()}
        />,
      );
    });

    expect(host.querySelector('[data-testid="daily-funnel-biggest-drop"]')?.textContent).toContain(
      "Biggest drop-off: Card 15 → Share · -100.0% (25 dropped)",
    );
    expect(
      host.querySelector('[data-testid="daily-funnel-dropoff-card_15_finish-to-share"]')?.textContent,
    ).toContain("0.0% kept");
    expect(host.querySelector('[data-testid="daily-funnel-unmeasured-warning"]')).toBeNull();
  });

  test("transition day after unrelated direct desktop landing preserves paid C2→C5 priority and warning on 390px layout", async () => {
    // Day 2 is fully measured; Day 1 had pre-upgrade paid rows plus a post-upgrade
    // direct desktop landing, so the filtered Day 1 response carries tracked_steps
    // without card_2 or share even though Day 1's counts object has 0 defaults.
    const transitionDayData: DailyFunnelUtmData = {
      ...SAMPLE_DATA,
      window_days: 2,
      start_day: "2024-06-09",
      end_day: "2024-06-10",
      summary_totals: {
        landing: 240,
        card_1_tap: 220,
        card_1: 200,
        card_2: 90,
        card_5: 125,
        card_10: 100,
        card_15_finish: 86,
        board_posted: 38,
        share: 28,
      },
      conversion_rates: {
        landing_to_card_1_tap: 91.7,
        landing_to_card_1: 83.3,
        card_1_to_card_2: 90.0,
        card_2_to_card_5: 50.0,
        card_1_to_card_5: 62.5,
        card_5_to_card_10: 80.0,
        card_10_to_finish: 86.0,
        finish_to_board: 44.2,
        finish_to_share: 77.8,
        landing_to_finish: 35.8,
        landing_to_board: 15.8,
        landing_to_share: 23.3,
      },
      rows: [
        {
          utm_source: "meta",
          utm_medium: "paid_social",
          utm_campaign: "winter_test",
          utm_content: "video_a",
          device_class: "mobile",
          counts: {
            landing: 240,
            card_1_tap: 220,
            card_1: 200,
            card_2: 90,
            card_5: 125,
            card_10: 100,
            card_15_finish: 86,
            board_posted: 38,
            share: 28,
          },
          rates: {
            landing_to_card_1_tap: 91.7,
            landing_to_card_1: 83.3,
            card_1_to_card_2: 90.0,
            card_2_to_card_5: 50.0,
            card_1_to_card_5: 62.5,
            card_5_to_card_10: 80.0,
            card_10_to_finish: 86.0,
            finish_to_board: 44.2,
            finish_to_share: 77.8,
            landing_to_finish: 35.8,
            landing_to_board: 15.8,
            landing_to_share: 23.3,
          },
        },
      ],
      per_card_dropoff: undefined,
      by_day: [
        {
          day_pt: "2024-06-10",
          counts: {
            landing: 120,
            card_1_tap: 110,
            card_1: 100,
            card_2: 90,
            card_5: 45,
            card_10: 40,
            card_15_finish: 36,
            board_posted: 18,
            share: 28,
          },
          tracked_steps: [
            "landing",
            "card_1_tap",
            "card_1",
            "card_2",
            "card_5",
            "card_10",
            "card_15_finish",
            "board_posted",
            "share",
          ],
          capped: false,
        },
        {
          day_pt: "2024-06-09",
          counts: {
            landing: 120,
            card_1_tap: 110,
            card_1: 100,
            card_2: 0,
            card_5: 80,
            card_10: 60,
            card_15_finish: 50,
            board_posted: 20,
            share: 0,
          },
          tracked_steps: [
            "landing",
            "card_1_tap",
            "card_1",
            "card_5",
            "card_10",
            "card_15_finish",
            "board_posted",
          ],
          capped: false,
        },
      ],
    };

    Object.defineProperty(window, "innerWidth", { configurable: true, value: 390 });
    await act(async () => {
      root.render(
        <DailyFunnelUtmCard
          data={transitionDayData}
          loading={false}
          error={undefined}
          days={2}
          onDaysChange={jest.fn()}
          utmSource="meta"
          onUtmSourceChange={jest.fn()}
          utmCampaign=""
          onUtmCampaignChange={jest.fn()}
          deviceClass=""
          onDeviceClassChange={jest.fn()}
        />,
      );
    });

    // Raw 2-day totals stay visible.
    expect(host.querySelector('[data-testid="daily-funnel-step-card_1"]')?.textContent).toContain("200");
    expect(host.querySelector('[data-testid="daily-funnel-step-card_2"]')?.textContent).toContain("90");
    expect(host.querySelector('[data-testid="daily-funnel-step-share"]')?.textContent).toContain("28");

    // Must keep C2 → C5 (NOT switch to Finish → Share or C1 → C2).
    expect(host.querySelector('[data-testid="daily-funnel-biggest-drop"]')?.textContent).toContain(
      "Biggest drop-off: Card 2 → Card 5 · -50.0% (45 dropped)",
    );
    const warning = host.querySelector('[data-testid="daily-funnel-unmeasured-warning"]');
    expect(warning?.textContent).toContain("1 earlier day lacks Card 2 or Share tracking");
    expect(warning?.textContent).toContain("comparing 1 measured day");
  });

  test("same-group post-upgrade completion through Share keeps Day 1 partial on 390px layout (no >100% C2→C5)", async () => {
    // Day 1 has raw card_2=1 and share=1 from a post-upgrade completion in the SAME
    // pre-upgrade paid mobile group, while tracked_steps remains frozen without card_2/share.
    const sameGroupTransitionData: DailyFunnelUtmData = {
      ...SAMPLE_DATA,
      window_days: 2,
      start_day: "2024-06-09",
      end_day: "2024-06-10",
      summary_totals: {
        landing: 241,
        card_1_tap: 221,
        card_1: 201,
        card_2: 91,
        card_5: 126,
        card_10: 101,
        card_15_finish: 87,
        board_posted: 39,
        share: 29,
      },
      conversion_rates: {
        landing_to_card_1_tap: 91.7,
        landing_to_card_1: 83.3,
        card_1_to_card_2: 90.0,
        card_2_to_card_5: 50.0,
        card_1_to_card_5: 62.5,
        card_5_to_card_10: 80.0,
        card_10_to_finish: 86.0,
        finish_to_board: 44.2,
        finish_to_share: 77.8,
        landing_to_finish: 35.8,
        landing_to_board: 15.8,
        landing_to_share: 23.3,
      },
      per_card_dropoff: undefined,
      by_day: [
        {
          day_pt: "2024-06-10",
          counts: {
            landing: 120,
            card_1_tap: 110,
            card_1: 100,
            card_2: 90,
            card_5: 45,
            card_10: 40,
            card_15_finish: 36,
            board_posted: 18,
            share: 28,
          },
          tracked_steps: [
            "landing",
            "card_1_tap",
            "card_1",
            "card_2",
            "card_5",
            "card_10",
            "card_15_finish",
            "board_posted",
            "share",
          ],
          capped: false,
        },
        {
          day_pt: "2024-06-09",
          counts: {
            landing: 121,
            card_1_tap: 111,
            card_1: 101,
            card_2: 1,
            card_5: 81,
            card_10: 61,
            card_15_finish: 51,
            board_posted: 21,
            share: 1,
          },
          tracked_steps: [
            "landing",
            "card_1_tap",
            "card_1",
            "card_5",
            "card_10",
            "card_15_finish",
            "board_posted",
          ],
          capped: false,
        },
      ],
    };

    Object.defineProperty(window, "innerWidth", { configurable: true, value: 390 });
    await act(async () => {
      root.render(
        <DailyFunnelUtmCard
          data={sameGroupTransitionData}
          loading={false}
          error={undefined}
          days={2}
          onDaysChange={jest.fn()}
          utmSource="meta"
          onUtmSourceChange={jest.fn()}
          utmCampaign=""
          onUtmCampaignChange={jest.fn()}
          deviceClass="mobile"
          onDeviceClassChange={jest.fn()}
        />,
      );
    });

    // Raw 2-day totals stay accurate (including the post-upgrade completion).
    expect(host.querySelector('[data-testid="daily-funnel-step-card_2"]')?.textContent).toContain("91");
    expect(host.querySelector('[data-testid="daily-funnel-step-share"]')?.textContent).toContain("29");
    // Priority stays Card 2 -> Card 5 (-50.0%, NOT Finish -> Share), warning stays visible.
    expect(host.querySelector('[data-testid="daily-funnel-biggest-drop"]')?.textContent).toContain(
      "Biggest drop-off: Card 2 → Card 5 · -50.0% (45 dropped)",
    );
    expect(host.querySelector('[data-testid="daily-funnel-unmeasured-warning"]')?.textContent).toContain(
      "1 earlier day lacks Card 2 or Share tracking",
    );

    // Day 1 alone (partial row with card_2=1, share=1) keeps Card 1->2, Card 2->5, and Finish->Share Pre-tracking.
    const day1OnlyData: DailyFunnelUtmData = {
      ...sameGroupTransitionData,
      window_days: 1,
      start_day: "2024-06-09",
      end_day: "2024-06-09",
      summary_totals: sameGroupTransitionData.by_day[1].counts,
      conversion_rates: {
        ...sameGroupTransitionData.conversion_rates,
        card_1_to_card_2: null,
        card_2_to_card_5: null,
        finish_to_share: null,
        landing_to_share: null,
      },
      by_day: [sameGroupTransitionData.by_day[1]],
    };
    await act(async () => {
      root.render(
        <DailyFunnelUtmCard
          data={day1OnlyData}
          loading={false}
          error={undefined}
          days={1}
          onDaysChange={jest.fn()}
          utmSource="meta"
          onUtmSourceChange={jest.fn()}
          utmCampaign=""
          onUtmCampaignChange={jest.fn()}
          deviceClass="mobile"
          onDeviceClassChange={jest.fn()}
        />,
      );
    });
    expect(
      host.querySelector('[data-testid="daily-funnel-dropoff-card_1-to-card_2"]')?.textContent,
    ).toContain("Pre-tracking");
    expect(
      host.querySelector('[data-testid="daily-funnel-dropoff-card_2-to-card_5"]')?.textContent,
    ).toContain("Pre-tracking");
    expect(
      host.querySelector('[data-testid="daily-funnel-dropoff-card_15_finish-to-share"]')?.textContent,
    ).toContain("Pre-tracking");
    expect(host.querySelector('[data-testid="daily-funnel-unmeasured-warning"]')).not.toBeNull();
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

  test("useDailyGame emits card_2 on index 1 and DailyResults emits share separately from board_posted", () => {
    const fs = require("node:fs") as typeof import("node:fs");
    const path = require("node:path") as typeof import("node:path");
    const useDailySource = fs.readFileSync(
      path.join(__dirname, "../../app/guess/useDailyGame.ts"),
      "utf8",
    );
    const resultsSource = fs.readFileSync(
      path.join(__dirname, "../../app/guess/DailyResults.tsx"),
      "utf8",
    );
    const cardSource = fs.readFileSync(
      path.join(__dirname, "../../components/admin/DailyFunnelUtmCard.tsx"),
      "utf8",
    );

    expect(useDailySource).toMatch(
      /else if \(game\.index === 1 && !isLegacyPack && isToday\) \{\s+recordDailyFunnelStep\("card_2", \{ roundKey: pack\.id \}\);/,
    );
    expect(useDailySource).toMatch(
      /else if \(game\.index === 5 && !isLegacyPack && isToday\) \{\s+recordDailyFunnelStep\("card_6", \{ roundKey: pack\.id \}\);\s+if \(dailyFunnelStepCounted\("five_card_result", pack\.id\)\) \{\s+recordDailyFunnelStep\("five_card_continue", \{ roundKey: pack\.id \}\);\s+\}/,
    );
    expect(useDailySource).not.toContain("recordCardSixForVersions");
    const shareCalls = resultsSource.match(/recordDailyFunnelStep\("share"/g) ?? [];
    expect(shareCalls).toHaveLength(2);
    expect(resultsSource).not.toContain('recordDailyFunnelStep("board_posted"');
    // Light-mode design token guard (3- or 6-digit hex colors, dark: prefix, slate palette)
    expect(cardSource).not.toMatch(/\bdark:/);
    expect(cardSource).not.toMatch(/\bbg-slate-/);
    expect(cardSource).not.toMatch(/#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})\b/);
  });

  test("five_card_continue and card_6 emit once per round, and raw tables distinguish untracked (n/a) from measured 0", async () => {
    resetDailyFunnelAttributionForTests();
    const calls: Array<{ url: string; init?: RequestInit }> = [];
    globalThis.fetch = jest.fn(async (url: string | URL | Request, init?: RequestInit) => {
      calls.push({ url: String(url), init });
      return { ok: true, status: 202, json: async () => ({ accepted: true }) } as unknown as Response;
    }) as unknown as typeof fetch;

    expect(recordDailyFunnelStep("card_6", { roundKey: "2024-12-11", search: "?utm_source=meta&utm_medium=paid_social&utm_campaign=c1", viewportWidth: 390 })).toBe(true);
    expect(recordDailyFunnelStep("card_6", { roundKey: "2024-12-11" })).toBe(false);
    expect(recordDailyFunnelStep("five_card_continue", { roundKey: "2024-12-11" })).toBe(true);
    expect(recordDailyFunnelStep("five_card_continue", { roundKey: "2024-12-11" })).toBe(false);

    expect(calls).toHaveLength(2);
    for (const c of calls) {
      expect(c.init?.credentials).toBe("omit");
      expect(c.init?.keepalive).toBe(true);
    }
    expect(JSON.parse(String(calls[0].init?.body)).step).toBe("card_6");
    expect(JSON.parse(String(calls[1].init?.body)).step).toBe("five_card_continue");

    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    try {
      await act(async () => {
        root.render(
          <DailyFunnelUtmCard
            data={{
              ...SAMPLE_DATA,
              summary_totals: {
                ...SAMPLE_DATA.summary_totals,
                five_card_continue: 0,
                card_6: 4,
                results_card_share: null,
              },
              tracked_steps: ["landing", "card_1_tap", "card_1", "card_2", "card_5", "five_card_continue", "card_6", "card_10", "card_15_finish", "board_posted", "share"],
              rows: [
                {
                  ...SAMPLE_DATA.rows[0],
                  counts: {
                    ...SAMPLE_DATA.rows[0].counts,
                    five_card_continue: 0,
                    card_6: 4,
                    results_card_share: null,
                  },
                  tracked_steps: ["landing", "card_1_tap", "card_1", "card_2", "card_5", "five_card_continue", "card_6", "card_10", "card_15_finish", "board_posted", "share"],
                },
              ],
              by_day: [
                {
                  day_pt: "2024-12-11",
                  counts: {
                    landing: 10,
                    card_1: 8,
                    card_5: 5,
                    five_card_continue: 0,
                    card_6: 4,
                    card_10: 2,
                    card_15_finish: 2,
                    board_posted: 1,
                    share: 1,
                    results_card_share: null,
                  },
                  tracked_steps: ["landing", "card_1", "card_5", "five_card_continue", "card_6", "card_10", "card_15_finish", "board_posted", "share"],
                  capped: false,
                },
                {
                  day_pt: "2024-12-10",
                  counts: {
                    landing: 10,
                    card_1: 8,
                    card_5: 5,
                    five_card_continue: 0,
                    card_6: 0,
                    card_10: 2,
                    card_15_finish: 2,
                    board_posted: 1,
                    share: 1,
                    results_card_share: null,
                  },
                  // Legacy pre-upgrade day: omits five_card_continue & card_6 from tracked_steps.
                  tracked_steps: ["landing", "card_1", "card_5", "card_10", "card_15_finish", "board_posted", "share"],
                  capped: false,
                },
              ],
              checkpoint_bridge: {
                stage_1_five_card: {
                  five_card_completion_rate: 52.7,
                  round_2_continuation_from_five_card_result: 0.0,
                  round_2_continuation_from_card_5: 50.0,
                  round_2_survival_rate: null,
                  five_card_share_rate: 22.2,
                  measured_days: 1,
                },
                stage_2_fifteen_card: {
                  full_finish_from_card_5: 20.7,
                  full_finish_from_card_6: 50.0,
                  results_total_share_rate: null,
                  measured_days: 1,
                },
              },
            }}
            loading={false}
            error={undefined}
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
      const bridge = host.querySelector('[data-testid="daily-funnel-checkpoint-bridge"]');
      expect(bridge).not.toBeNull();
      expect(bridge?.textContent).toContain("5-Card Continue / 5-Card Result");
      expect(bridge?.textContent).toContain("0.0%");
      expect(bridge?.textContent).toContain("n/a");
      expect(bridge?.textContent).not.toMatch(/—|–/);

      // Summary strip: tracked measured 0 renders "0", unwired results_card_share renders "n/a".
      expect(host.querySelector('[data-testid="daily-funnel-step-five_card_continue"]')?.textContent).toContain("0");
      expect(host.querySelector('[data-testid="daily-funnel-step-five_card_continue"]')?.textContent).not.toContain("n/a");
      expect(host.querySelector('[data-testid="daily-funnel-step-results_card_share"]')?.textContent).toContain("n/a");

      // By-Pacific-Day raw table: tracked day shows "0" for measured five_card_continue, legacy day shows "n/a".
      const tables = host.querySelectorAll("table");
      const byDayRows = Array.from(tables[tables.length - 1].querySelectorAll("tbody tr"));
      expect(byDayRows[0].textContent).toContain("2024-12-11");
      expect(byDayRows[0].textContent).toContain("n/a");
      expect(byDayRows[1].textContent).toContain("2024-12-10");
      // Legacy day omits five_card_continue & card_6 -> both cells show "n/a" (more n/a cells than tracked day).
      const trackedNa = (byDayRows[0].textContent?.match(/n\/a/g) ?? []).length;
      const legacyNa = (byDayRows[1].textContent?.match(/n\/a/g) ?? []).length;
      expect(legacyNa).toBeGreaterThan(trackedNa);
    } finally {
      await act(async () => {
        root.unmount();
      });
      host.remove();
    }
  });

  test("Checker #8230601431: missing day with tracked_steps=[] shows n/a (not 0), measured stop shows 0, and dailyFunnelStepCounted ties five_card_result to its ad", async () => {
    resetDailyFunnelAttributionForTests();
    globalThis.fetch = jest.fn(async () => ({
      ok: true,
      status: 202,
      json: async () => ({ accepted: true }),
    }) as unknown as Response) as typeof fetch;

    // Ad A earns five_card_result -> counted under Ad A, NOT under Ad B in same tab.
    recordDailyFunnelStep("five_card_result", {
      roundKey: "2024-12-11",
      search: "?utm_source=meta&utm_medium=paid_social&utm_campaign=c1&utm_content=ad_a",
      viewportWidth: 390,
    });
    expect(dailyFunnelStepCounted("five_card_result", "2024-12-11")).toBe(true);

    // Switching the same tab to paid link B updates attribution -> Ad B has NOT earned five_card_result.
    captureDailyFunnelAttribution(
      "?utm_source=meta&utm_medium=paid_social&utm_campaign=c1&utm_content=ad_b",
      390,
    );
    expect(dailyFunnelStepCounted("five_card_result", "2024-12-11")).toBe(false);

    // Full reload clears in-memory state too -> Ad B has NOT earned five_card_result.
    resetDailyFunnelAttributionForTests();
    captureDailyFunnelAttribution(
      "?utm_source=meta&utm_medium=paid_social&utm_campaign=c1&utm_content=ad_b",
      390,
    );
    expect(dailyFunnelStepCounted("five_card_result", "2024-12-11")).toBe(false);

    // Render 2-day report: Day 1 measured stop (card_6=0, five_card_continue=0), Day 2 missing (tracked_steps: []).
    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    try {
      await act(async () => {
        root.render(
          <DailyFunnelUtmCard
            data={{
              ...SAMPLE_DATA,
              window_days: 2,
              start_day: "2024-12-10",
              end_day: "2024-12-11",
              summary_totals: {
                landing: 1,
                card_1_tap: 1,
                card_1: 1,
                card_2: 1,
                card_5: 1,
                five_card_result: 1,
                five_card_continue: 0,
                card_6: 0,
                card_10: 0,
                card_15_finish: 0,
                board_posted: 0,
                share: 0,
                results_card_share: null,
              },
              tracked_steps: [
                "landing", "card_1_tap", "card_1", "card_2", "card_5",
                "five_card_result", "five_card_continue", "card_6", "card_10",
                "card_15_finish", "board_posted", "share",
              ],
              rows: [],
              by_day: [
                {
                  day_pt: "2024-12-11",
                  counts: {
                    landing: 1,
                    card_1_tap: 1,
                    card_1: 1,
                    card_2: 1,
                    card_5: 1,
                    five_card_result: 1,
                    five_card_continue: 0,
                    card_6: 0,
                    card_10: 0,
                    card_15_finish: 0,
                    board_posted: 0,
                    share: 0,
                    results_card_share: null,
                  },
                  tracked_steps: [
                    "landing", "card_1_tap", "card_1", "card_2", "card_5",
                    "five_card_result", "five_card_continue", "card_6", "card_10",
                    "card_15_finish", "board_posted", "share",
                  ],
                  capped: false,
                },
                {
                  day_pt: "2024-12-10",
                  counts: {
                    landing: 0,
                    card_1_tap: 0,
                    card_1: 0,
                    card_2: 0,
                    card_5: 0,
                    five_card_result: 0,
                    five_card_continue: 0,
                    card_6: 0,
                    card_10: 0,
                    card_15_finish: 0,
                    board_posted: 0,
                    share: 0,
                    results_card_share: null,
                  },
                  tracked_steps: [],
                  capped: false,
                },
              ],
            }}
            loading={false}
            error={undefined}
            days={2}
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

      const tables = host.querySelectorAll("table");
      const byDayTable = tables[tables.length - 1];
      const headers = Array.from(byDayTable.querySelectorAll("thead th")).map((th) => th.textContent?.trim());
      const c6Idx = headers.indexOf("C6");
      const contIdx = headers.indexOf("5C cont.");
      const resShareIdx = headers.indexOf("Card sh.");
      expect(c6Idx).toBeGreaterThan(0);
      expect(contIdx).toBeGreaterThan(0);
      expect(resShareIdx).toBeGreaterThan(0);

      const rows = Array.from(byDayTable.querySelectorAll("tbody tr"));
      const measuredCells = Array.from(rows[0].querySelectorAll("td")).map((td) => td.textContent?.trim());
      const missingCells = Array.from(rows[1].querySelectorAll("td")).map((td) => td.textContent?.trim());

      // Measured stop day shows genuine "0" for C6 and 5C cont., and "n/a" for unwired Card sh.
      expect(measuredCells[c6Idx]).toBe("0");
      expect(measuredCells[contIdx]).toBe("0");
      expect(measuredCells[resShareIdx]).toBe("n/a");

      // Missing day (tracked_steps: []) shows "n/a" for C6, 5C cont., and Card sh.
      expect(missingCells[c6Idx]).toBe("n/a");
      expect(missingCells[contIdx]).toBe("n/a");
      expect(missingCells[resShareIdx]).toBe("n/a");
    } finally {
      await act(async () => {
        root.unmount();
      });
      host.remove();
    }
  });
});
