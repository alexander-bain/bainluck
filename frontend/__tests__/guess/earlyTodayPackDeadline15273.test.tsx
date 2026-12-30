/** @jest-environment jsdom */
// The page's eight-second deadline holds for a paid link's early answer through its last byte
// (#15273, ruling 916): headers that came with a body that stalls are given up like any request,
// a late body changes nothing, and the retry is counted once for the same ad.
import React, { act } from "react";
import { createRoot } from "react-dom/client";

// No version of card 1 is drawn here, so every ad visitor sees it as it was. `cardOneVersions15273` has the rest.
jest.mock("@/lib/guess/versions", () => ({ ...jest.requireActual("@/lib/guess/versions"), drawVersion: jest.fn() }));
jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import GuessPageClient from "@/app/guess/GuessPageClient";
import { resetDailyFunnelAttributionForTests } from "@/lib/guess/dailyFunnelAttribution";
import { EARLY_TODAY_PACK_KEY } from "@/lib/guess/earlyTodayPack";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2025-11-18";
const PACK: GamePack = {
  ...GUESS_PACK,
  id: DAY,
  code: "p15273late",
  cards: GUESS_PACK.cards.map((card, i) => (i === 0 ? { ...card, prompt: "Today's first card, made up for this test" } : card)),
};
const TODAY = { day: DAY, today_day: DAY, is_today: true, edition_code: PACK.code, pack: PACK };
const AD = "/guess?utm_source=meta&utm_medium=paid&utm_campaign=made_up&utm_content=ad1";
const DEADLINE_MS = 8000;

function reply(status: number, body: unknown): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as unknown as Response;
}

describe("#15273: a paid link's early answer is held to the page's deadline through its body", () => {
  const realFetch = globalThis.fetch;
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot> | null = null;
  const holder = () => window as unknown as Record<string, unknown>;
  const find = (testId: string) => host.querySelector<HTMLElement>(`[data-testid="${testId}"]`);
  const todayAsks = () => jest.mocked(globalThis.fetch).mock.calls.filter(([input]) => String(input).includes("/api/guess/today"));
  const counted = (): { step: string; utm_source?: string; utm_medium?: string; utm_campaign?: string; utm_content?: string }[] =>
    jest
      .mocked(globalThis.fetch)
      .mock.calls.filter(([input]) => String(input).includes("/api/guess/funnel/event"))
      .map(([, init]) => JSON.parse(String(init?.body)));

  async function settle(): Promise<void> {
    for (let i = 0; i < 30; i++) {
      await act(async () => {
        await Promise.resolve();
        await Promise.resolve();
      });
    }
  }

  beforeEach(() => {
    jest.useFakeTimers({ doNotFake: ["nextTick", "setImmediate", "clearImmediate", "queueMicrotask"], now: new Date("2025-11-18T19:00:00Z") });
    window.localStorage.clear();
    window.sessionStorage.clear();
    resetDailyFunnelAttributionForTests();
    saveBetCheckAnswer("no");
    window.scrollTo = jest.fn();
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      if (String(input).includes("/api/guess/today")) return reply(200, TODAY);
      return reply(200, { entries: [] });
    }) as typeof fetch;
    host = document.body.appendChild(document.createElement("div"));
  });
  afterEach(async () => {
    if (root) await act(async () => root?.unmount());
    root = null;
    document.body.innerHTML = "";
    delete holder()[EARLY_TODAY_PACK_KEY];
    globalThis.fetch = realFetch;
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.replaceState(null, "", "/");
    jest.useRealTimers();
  });

  it("gives up at the deadline, ignores the late body, and counts the retry once for the same ad", async () => {
    let release: (body: unknown) => void = () => {};
    const body = new Promise<unknown>((resolve) => {
      release = resolve;
    });
    const cancel = jest.fn();
    // Headers came at once; the body stalls.
    holder()[EARLY_TODAY_PACK_KEY] = {
      at: Date.now(),
      response: Promise.resolve({ ok: true, status: 200, json: () => body }),
      abort: cancel,
    };

    window.history.replaceState(null, "", AD);
    root = createRoot(host);
    await act(async () => root?.render(<GuessPageClient />));
    await settle();
    // Waiting on the body: no card, no notice, nothing counted, nothing else asked.
    expect(find("card")).toBeNull();
    expect(find("fallback-edition-banner")).toBeNull();
    expect(todayAsks()).toHaveLength(0);
    expect(counted()).toEqual([]);

    await act(async () => {
      jest.advanceTimersByTime(DEADLINE_MS - 1);
    });
    await settle();
    expect(find("fallback-edition-banner")).toBeNull();

    // The deadline: the visitor gets the notice and the retry, as for any request that stalls.
    await act(async () => {
      jest.advanceTimersByTime(1);
    });
    await settle();
    expect(find("fallback-edition-banner")?.getAttribute("data-fallback-kind")).toBe("failed");
    expect(find("retry-live-button")).not.toBeNull();
    expect(cancel).toHaveBeenCalledTimes(1);
    expect(counted().filter((e) => e.step === "landing")).toEqual([]);
    const shownAtDeadline = host.textContent;

    // The stalled body arrives after all. Nothing on the screen changes and nothing is counted.
    release(TODAY);
    await settle();
    await act(async () => {
      jest.advanceTimersByTime(2000);
    });
    await settle();
    expect(host.textContent).toBe(shownAtDeadline);
    expect(find("fallback-edition-banner")).not.toBeNull();
    expect(host.textContent).not.toContain("Today's first card, made up for this test");
    expect(counted().filter((e) => e.step === "landing")).toEqual([]);
    expect(todayAsks()).toHaveLength(0);

    // The retry asks in the usual way, opens today's card 1, and is one landing for the same ad.
    await act(async () => find("retry-live-button")?.click());
    await settle();
    expect(todayAsks()).toHaveLength(1);
    expect(find("fallback-edition-banner")).toBeNull();
    expect(find("prompt")?.textContent).toBe("Today's first card, made up for this test");
    const landings = counted().filter((e) => e.step === "landing");
    expect(landings).toHaveLength(1);
    expect(landings[0]).toMatchObject({ utm_source: "meta", utm_medium: "paid", utm_campaign: "made_up", utm_content: "ad1" });
  });

  it("a whole early answer opens card 1 and counts one landing, with no second request", async () => {
    holder()[EARLY_TODAY_PACK_KEY] = { at: Date.now(), response: Promise.resolve(reply(200, TODAY)), abort: jest.fn() };
    window.history.replaceState(null, "", AD);
    root = createRoot(host);
    await act(async () => root?.render(<GuessPageClient />));
    await settle();
    expect(find("prompt")?.textContent).toBe("Today's first card, made up for this test");
    expect(todayAsks()).toHaveLength(0);
    expect(counted().filter((e) => e.step === "landing")).toHaveLength(1);
    // Long after, nothing gives up on a request that finished.
    await act(async () => {
      jest.advanceTimersByTime(DEADLINE_MS * 2);
    });
    await settle();
    expect(find("fallback-edition-banner")).toBeNull();
    expect(counted().filter((e) => e.step === "landing")).toHaveLength(1);
  });
});
