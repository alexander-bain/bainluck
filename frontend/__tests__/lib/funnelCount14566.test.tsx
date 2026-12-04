/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("swr", () => ({
  __esModule: true,
  default: jest.fn(),
}));

import useSWR from "swr";
import { AdminFunnelSummarySection } from "@/components/admin/AdminEvalsStrip";
import {
  _resetFunnelQueueForTest,
  checkAndRecordFunnelReturn,
  flushFunnelCounts,
  recordFirstFollowOnce,
  recordFunnelStep,
} from "@/lib/funnelCount";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const useSWRMock = useSWR as jest.Mock;

describe("Anonymous funnel counter client (#14566, 608: A)", () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    jest.useFakeTimers({ now: new Date("2026-12-04T20:00:00Z") });
    window.localStorage.clear();
    _resetFunnelQueueForTest();
    delete (window as { gtag?: unknown }).gtag;
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      status: 202,
      json: async () => ({ accepted: 1, incremented_total: 1 }),
    }) as unknown as typeof fetch;
  });

  afterEach(() => {
    jest.useRealTimers();
    global.fetch = originalFetch;
    useSWRMock.mockReset();
  });

  it("sends only closed fields without cookies, consent, or gtag", async () => {
    // Explicit declined telemetry consent in storage must not block anonymous aggregate step counts.
    window.localStorage.setItem("bainluck_telemetry_consent_v1", "denied");

    recordFunnelStep("G", "arrived", { now: new Date("2026-12-04T20:00:00Z") });
    recordFunnelStep("G", "arrived", { now: new Date("2026-12-04T20:01:00Z") });
    recordFunnelStep("G", "first_card_answered", { now: new Date("2026-12-04T20:02:00Z") });
    await flushFunnelCounts();

    const fetchMock = global.fetch as jest.Mock;
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url.endsWith("/api/funnel/count")).toBe(true);
    expect(init.credentials).toBe("omit");
    expect((window as { gtag?: unknown }).gtag).toBeUndefined();

    const parsed = JSON.parse(String(init.body));
    expect(parsed.items).toEqual([
      { step: "arrived", door: "G", day_pt: "2026-12-04", app_version: "web", count: 2 },
      { step: "first_card_answered", door: "G", day_pt: "2026-12-04", app_version: "web", count: 1 },
    ]);
    for (const item of parsed.items as Record<string, unknown>[]) {
      expect(Object.keys(item).sort()).toEqual(["app_version", "count", "day_pt", "door", "step"]);
      for (const banned of ["user_id", "device_id", "session_id", "card_id", "answer", "group_code"]) {
        expect(item).not.toHaveProperty(banned);
      }
    }
  });

  it("derives opened_next_day and opened_within_week once locally from first-open PT date", async () => {
    // Day 0: sets first open date without emitting a return step
    checkAndRecordFunnelReturn("S", new Date("2026-12-01T20:00:00Z"));
    await flushFunnelCounts();
    expect(global.fetch).not.toHaveBeenCalled();

    // Day +1: emits opened_next_day and opened_within_week once
    checkAndRecordFunnelReturn("S", new Date("2026-12-02T20:00:00Z"));
    await flushFunnelCounts();
    const fetchMock = global.fetch as jest.Mock;
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const firstBody = JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body));
    expect(firstBody.items.map((item: { step: string }) => item.step)).toEqual([
      "opened_next_day",
      "opened_within_week",
    ]);

    // Repeat check later in week: no duplicate emission
    checkAndRecordFunnelReturn("S", new Date("2026-12-04T20:00:00Z"));
    await flushFunnelCounts();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("records first_follow at most once per browser", async () => {
    expect(recordFirstFollowOnce("E")).toBe(true);
    expect(recordFirstFollowOnce("E")).toBe(false);
    await flushFunnelCounts();
    const fetchMock = global.fetch as jest.Mock;
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const body = JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body));
    expect(body).toEqual({
      step: "first_follow",
      door: "E",
      day_pt: "2026-12-04",
      app_version: "web",
      count: 1,
    });
  });

  it("renders morning funnel summary table per door in AdminFunnelSummarySection", async () => {
    useSWRMock.mockReturnValue({
      data: {
        window_days: 7,
        start_day: "2026-11-28",
        end_day: "2026-12-04",
        available: true,
        steps: ["arrived", "first_card_answered", "first_follow"],
        doors: [
          { door: "G", totals: { arrived: 24, first_card_answered: 19, first_follow: 4 }, per_day: [] },
          { door: "S", totals: { arrived: 12, first_card_answered: 0, first_follow: 6 }, per_day: [] },
          { door: "E", totals: { arrived: 8, first_card_answered: 0, first_follow: 3 }, per_day: [] },
        ],
      },
      error: undefined,
      isLoading: false,
    });

    const host = document.createElement("div");
    document.body.appendChild(host);
    let root: Root | null = null;
    await act(async () => {
      root = createRoot(host);
      root.render(<AdminFunnelSummarySection secret="test-secret" />);
    });
    const html = host.innerHTML;
    expect(html).toContain("New-Person Funnel (7d, Anonymous Step Counts)");
    expect(html).toContain("Door G (/guess)");
    expect(html).toContain("Door S (Store / Discover)");
    expect(html).toContain("Door E (Shared Link)");
    expect(html).toContain("24");
    expect(html).toContain("19");
    await act(async () => {
      root?.unmount();
    });
    host.remove();
  });
});
