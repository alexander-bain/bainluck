/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import GuessPageClient from "@/app/guess/GuessPageClient";
import { resetDailyFunnelAttributionForTests } from "@/lib/guess/dailyFunnelAttribution";
import { fullGuess } from "@/lib/guess/engine";
import { INVITE_TEST } from "@/lib/guess/fiveCardInvite";
import { friendQuestionFrom, questionInWords, questionShareText } from "@/lib/guess/oneQuestion";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";
import { AFTER_FIVE_TEST, resetVersionsForTests, VERSIONS_STORE } from "@/lib/guess/versions";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2025-11-18";
const PACK: GamePack = { ...GUESS_PACK, id: DAY, code: "p15273inv" };
const AD = "/guess?utm_source=meta&utm_medium=paid_social&utm_campaign=made_up&utm_content=ad_a";
const RIGHT = PACK.cards.slice(0, 5).map(fullGuess);
/** Cards 1, 3 and 4 right. Card 2 is the biggest miss. */
const PICKS = RIGHT.map((guess, i) => (i === 1 || i === 4 ? 1 - guess : guess));

describe("#15273: three invitations on an ad visitor's five-card score, shown at once", () => {
  const realFetch = globalThis.fetch;
  const realScrollTo = window.scrollTo;
  const realShare = (navigator as { share?: unknown }).share;
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot> | null = null;
  let share: jest.Mock;
  const find = (testId: string) => host.querySelector<HTMLElement>(`[data-testid="${testId}"]`);

  async function settle(done: () => boolean): Promise<void> {
    for (let i = 0; i < 35 && !done(); i++) {
      await act(async () => {
        for (let turn = 0; turn < 4; turn++) await Promise.resolve();
      });
    }
  }

  async function click(testId: string): Promise<void> {
    const el = find(testId);
    if (!el) throw new Error(`Nothing to click: ${testId}`);
    jest.setSystemTime(Date.now() + 1000);
    await act(async () => el.click());
    jest.setSystemTime(Date.now() + 1000);
  }

  async function open(address: string): Promise<void> {
    window.history.replaceState(null, "", address);
    root = createRoot(host);
    await act(async () => root?.render(<GuessPageClient />));
    await settle(() => ["card", "guess-home-container"].some((id) => find(id) !== null));
  }

  async function playToScore(): Promise<void> {
    for (const pick of PICKS) {
      await click(`tap-${pick}`);
      if (find("lock-button")) await click("lock-button");
      await click("next-button");
    }
  }

  /** What was counted for this test: version, then steps. */
  function counted(): string[][] {
    return jest
      .mocked(globalThis.fetch)
      .mock.calls.filter(([input]) => String(input).includes("/api/guess/versions/step"))
      .map(([, init]) => JSON.parse(String(init?.body)))
      .filter((message) => message.test === INVITE_TEST)
      .map((message) => [message.version, ...message.steps]);
  }

  beforeEach(() => {
    jest.useFakeTimers({
      doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "queueMicrotask"],
      now: new Date(`${DAY}T19:00:00Z`),
    });
    window.localStorage.clear();
    window.sessionStorage.clear();
    resetVersionsForTests();
    // The score on its own screen, where the invitation is. `afterFiveVersions15273` has the bar.
    window.sessionStorage.setItem(
      VERSIONS_STORE,
      JSON.stringify({ [AFTER_FIVE_TEST]: { round: DAY, version: "a", owed: [], told: [] } }),
    );
    resetDailyFunnelAttributionForTests();
    saveBetCheckAnswer("no");
    window.scrollTo = jest.fn();
    share = jest.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "share", { configurable: true, value: share });
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const body = String(input).includes("/api/guess/today")
        ? { day: DAY, today_day: DAY, is_today: true, edition_code: PACK.code, pack: PACK }
        : { entries: [] };
      return { ok: true, status: 200, json: async () => body } as unknown as Response;
    }) as typeof fetch;
    host = document.body.appendChild(document.createElement("div"));
  });

  afterEach(async () => {
    if (root) await act(async () => root?.unmount());
    root = null;
    host.remove();
    globalThis.fetch = realFetch;
    window.scrollTo = realScrollTo;
    Object.defineProperty(navigator, "share", { configurable: true, value: realShare });
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.replaceState(null, "", "/");
    jest.restoreAllMocks();
    jest.useRealTimers();
  });

  test.each([
    [0, "a", "Ask a friend that one", "five_card_surprise"],
    [0.4, "b", "Send it to a friend", "five_card_surprise_b"],
    [0.9, "c", "Challenge a friend", "five_card_surprise_c"],
  ])("a roll of %s shows version %s, counts it apart and tags its link", async (roll, version, button, tag) => {
    jest.spyOn(Math, "random").mockReturnValue(roll);
    await open(AD);
    await playToScore();
    expect(find("five-card-score")?.textContent).toBe("You got 3 of 5");
    expect(find("ask-a-friend-send")?.textContent).toBe(button);
    expect(counted()).toEqual([[version, "five_card_result"]]);
    expect(find("five-card-challenge")?.textContent ?? null).toBe(version === "c" ? "You 3vsFriend ?" : null);
    // Text cut to a number of lines shows the top of the next one if the same element is padded below.
    const cut = [...find("five-card-result")!.querySelectorAll('[class*="line-clamp-"]')];
    expect(cut.length).toBeGreaterThan(0);
    for (const el of cut) expect(el.getAttribute("class")).not.toMatch(/(^|\s|:)(p|py|pb)-(?!0(\s|$))/);

    await click("ask-a-friend-send");
    await settle(() => counted().length > 1);
    expect(counted()).toEqual([[version, "five_card_result"], [version, "five_card_share"]]);
    const { text, url } = share.mock.calls[0][0];
    const link = new URL(url).searchParams;
    expect(link.get("utm_content")).toBe(tag);
    // Every version sends the same one card, with the same pick for the friend to answer.
    expect(friendQuestionFrom(link, PACK)).toEqual({ index: 1, pick: PICKS[1] });
    if (version === "c") {
      expect(text).toContain("I got 3 of 5");
      expect(text).toContain(questionInWords(PACK.cards[1]));
    } else {
      expect(text).toBe(questionShareText(PACK.cards[1], PICKS[1]));
    }
  });

  describe("on an iPhone, version b opens Messages", () => {
    let away: jest.SpyInstance;
    beforeEach(async () => {
      jest.spyOn(Math, "random").mockReturnValue(0.4);
      jest
        .spyOn(window.navigator, "userAgent", "get")
        .mockReturnValue("Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 [FBAN/FBIOS]");
      away = jest.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
      await open(AD);
      await playToScore();
      // Messages does not open in a test.
      find("ask-a-friend-send")!.addEventListener("click", (event) => event.preventDefault());
    });

    it("with the message and the link written, and counts it when the page is left for it", async () => {
      const link = find("ask-a-friend-send") as HTMLAnchorElement;
      expect(link.textContent).toBe("Text it to a friend");
      const [start, body] = link.getAttribute("href")!.split("body=");
      expect(start).toBe("sms:?&");
      const [text, url] = decodeURIComponent(body).split("\n");
      expect(text).toBe(questionShareText(PACK.cards[1], PICKS[1]));
      expect(find("five-card-ask-line")?.textContent).toBe(text);
      expect(friendQuestionFrom(new URL(url).searchParams, PACK)).toEqual({ index: 1, pick: PICKS[1] });

      await click("ask-a-friend-send");
      expect(counted()).toEqual([["b", "five_card_result"]]);
      away.mockReturnValue("hidden");
      await act(async () => void document.dispatchEvent(new Event("visibilitychange")));
      await settle(() => counted().length > 1);
      expect(counted()).toEqual([["b", "five_card_result"], ["b", "five_card_share"]]);
      // Coming back and leaving again is not another share.
      await act(async () => void document.dispatchEvent(new Event("visibilitychange")));
      expect(counted()).toHaveLength(2);
      expect(share).not.toHaveBeenCalled();
    });

    /** Three seconds after the tap, still on the page. */
    async function stuck(): Promise<HTMLElement> {
      const wait = jest.spyOn(window, "setTimeout");
      await click("ask-a-friend-send");
      const timer = wait.mock.calls.find(([, ms]) => ms === 3000);
      await act(async () => (timer![0] as () => void)());
      const other = host.querySelector<HTMLElement>('[data-testid="text-a-friend-stuck"] [data-testid="ask-a-friend-send"]');
      expect(other?.textContent).toBe("Send it another way");
      return other!;
    }
    async function leave(): Promise<void> {
      away.mockReturnValue("hidden");
      await act(async () => {
        document.dispatchEvent(new Event("visibilitychange"));
        for (let turn = 0; turn < 8; turn++) await Promise.resolve();
      });
    }

    it("offers the ordinary share when Messages doesn't open, and counts that once", async () => {
      const other = await stuck();
      expect(counted()).toEqual([["b", "five_card_result"]]);
      await act(async () => other.click());
      await settle(() => counted().length > 1);
      await leave();
      expect(share).toHaveBeenCalledTimes(1);
      expect(counted()).toEqual([["b", "five_card_result"], ["b", "five_card_share"]]);
    });

    it("counts nothing when that share is canceled and the page is left soon after", async () => {
      share.mockRejectedValue(Object.assign(new Error("closed"), { name: "AbortError" }));
      const other = await stuck();
      await act(async () => other.click());
      await leave();
      expect(share).toHaveBeenCalledTimes(1);
      expect(counted()).toEqual([["b", "five_card_result"]]);
    });

    it("counts nothing when the page is left long after the tap", async () => {
      const wait = jest.spyOn(window, "setTimeout");
      await click("ask-a-friend-send");
      const last = wait.mock.calls.find(([, ms]) => ms === 10_000);
      await act(async () => (last![0] as () => void)());
      await leave();
      expect(counted()).toEqual([["b", "five_card_result"]]);
    });
  });

  // The tab's storage is gone, and with it the version. The screen is version a's, but nobody drew it.
  it.each([["directly", "/guess"], ["by the same ad", AD]])("a score opened again in a new tab, %s, is in no version", async (_how, address) => {
    jest.spyOn(Math, "random").mockReturnValue(0.4);
    await open(AD);
    await playToScore();
    await act(async () => root?.unmount());
    window.sessionStorage.clear();
    resetVersionsForTests();
    jest.mocked(globalThis.fetch).mockClear();

    await open(address);
    await settle(() => find("carry-on") !== null || find("ask-a-friend-send") !== null);
    if (find("carry-on")) await click("carry-on");
    await settle(() => find("ask-a-friend-send") !== null);
    await click("ask-a-friend-send");
    const link = new URL(share.mock.calls[0][0].url).searchParams;
    expect(link.get("utm_content")).toBe("five_card_surprise_other");
    expect(friendQuestionFrom(link, PACK)).toEqual({ index: 1, pick: PICKS[1] });
    expect(counted()).toEqual([]);
  });

  it("draws nothing for an ordinary visitor", async () => {
    await open("/guess?from=start");
    await playToScore();
    expect(find("five-card-ask")).toBeNull();
    expect(counted()).toEqual([]);
  });
});
