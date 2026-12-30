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
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { friendScoreFrom, scoreBackUrl } from "@/lib/guess/scoreBack";
import { buildGuessShareMetadata } from "@/lib/guess/sharePreview";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";
import { resetVersionsForTests } from "@/lib/guess/versions";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2025-11-18";
const PACK: GamePack = { ...GUESS_PACK, id: DAY, code: "p15273back" };
const RIGHT = PACK.cards.slice(0, 5).map(fullGuess);
const FROM_A_FRIEND =
  `/guess?c=invite&day=${DAY}&ask=0&utm_content=one_question&utm_source=share&utm_medium=web&utm_campaign=game`;
const linkFor = (score: number) => {
  const { pathname, search } = new URL(scoreBackUrl(PACK, score));
  return `${pathname}${search}`;
};

describe("#15273: what a score sent back holds", () => {
  it("is the day and how many of five, and is read only when it is whole", () => {
    const params = new URL(scoreBackUrl(PACK, 4)).searchParams;
    expect(friendScoreFrom(params, PACK)).toBe(4);
    expect(params.get("utm_content")).toBe("score_back");
    for (const [key, value] of [["five", "6"], ["five", "4x"], ["day", "2025-11-17"], ["c", "other"], ["group", "abc"], ["ask", "1"]]) {
      const broken = new URLSearchParams(params);
      broken.set(key, value);
      expect(friendScoreFrom(broken, PACK)).toBeNull();
    }
  });

  it("previews as a score to beat", () => {
    const params = Object.fromEntries(new URL(scoreBackUrl(PACK, 4)).searchParams);
    const meta = buildGuessShareMetadata({ pack: PACK, rawC: params.c, rawDay: params.day, rawFive: params.five });
    expect(meta.openGraph?.title).toBe("Your friend got 4 of 5. What did you get?");
    expect(String(meta.alternates?.canonical)).toContain("five=4");
  });
});

describe("#15273: two scores side by side", () => {
  const realFetch = globalThis.fetch;
  const realScrollTo = window.scrollTo;
  const realShare = (navigator as { share?: unknown }).share;
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot> | null = null;
  let share: jest.Mock;
  let packVersion: string | undefined;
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
  }

  async function open(address: string): Promise<void> {
    window.history.replaceState(null, "", address);
    root = createRoot(host);
    await act(async () => root?.render(<GuessPageClient />));
    await settle(() => ["card", "guess-home-container"].some((id) => find(id) !== null));
  }

  beforeEach(() => {
    jest.useFakeTimers({
      doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "queueMicrotask"],
      now: new Date(`${DAY}T19:00:00Z`),
    });
    window.localStorage.clear();
    window.sessionStorage.clear();
    resetVersionsForTests();
    resetDailyFunnelAttributionForTests();
    saveBetCheckAnswer("no");
    window.scrollTo = jest.fn();
    packVersion = undefined;
    share = jest.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "share", { configurable: true, value: share });
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const body = String(input).includes("/api/guess/today")
        ? { day: DAY, today_day: DAY, is_today: true, edition_code: PACK.code, pack_version: packVersion, pack: PACK }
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
    jest.useRealTimers();
  });

  const play = async (picks: number[]) => {
    for (const pick of picks) {
      await click(`tap-${pick}`);
      if (find("lock-button")) await click("lock-button");
      await click("next-button");
    }
  };

  it("lets a friend send theirs back after five cards", async () => {
    await open(FROM_A_FRIEND);
    await play([1 - RIGHT[0], ...RIGHT.slice(1)]);
    expect(find("step-end")).not.toBeNull();
    expect(find("ask-a-friend-send")?.textContent).toBe("Send your score back");
    await click("ask-a-friend-send");
    const { text, url } = share.mock.calls[0][0];
    expect(text).toBe("I got 4 of 5 on the first 5 cards. What did you get?");
    expect(friendScoreFrom(new URL(url).searchParams, PACK)).toBe(4);
  });

  it("offers it to nobody who didn't come from a friend", async () => {
    await open("/guess?from=start");
    await play(RIGHT);
    expect(find("step-end")).not.toBeNull();
    expect(find("ask-a-friend-send")).toBeNull();
  });

  /** Leaves a solo game on this browser with this many of the first five right. */
  const played = (right: number, version?: string) => {
    const guesses = PACK.cards.map((_, i) => (i < 5 ? (i < right ? RIGHT[i] : 1 - RIGHT[i]) : null));
    saveGame({
      packId: DAY,
      phase: "play",
      index: 5,
      turn: 0,
      here: [{ ...emptyEntry(PACK, "You", "here"), guesses }],
      link: [],
      ...(version ? { packVersion: version } : {}),
    });
  };

  it("puts both scores together for whoever sent the card, and lets them answer", async () => {
    played(3);
    await open(linkFor(4));
    expect(find("two-scores")?.textContent).toContain("You 3, your friend 4");
    expect(find("two-scores")?.textContent).toContain("Your friend wins this one. New cards tomorrow. That's the rematch.");
    expect(find("carry-on")).not.toBeNull();
    await click("ask-a-friend-send");
    expect(friendScoreFrom(new URL(share.mock.calls[0][0].url).searchParams, PACK)).toBe(3);
  });

  it("tells someone without a score to play, and compares once they have", async () => {
    await open(linkFor(4));
    expect(find("two-scores")?.textContent).toContain("Your friend got 4 of 5.");
    await click("start-button");
    await settle(() => find("card") !== null);
    await play(RIGHT);
    await act(async () => {
      jest.advanceTimersByTime(2_000);
    });
    expect(find("two-scores")?.textContent).toContain("You 5, your friend 4");
    expect(find("two-scores")?.textContent).toContain("You win this one.");
  });

  it("forgets the old score when they start over, and shows and sends the new one", async () => {
    played(5);
    await open(linkFor(4));
    expect(find("two-scores")?.textContent).toContain("You 5, your friend 4");
    await click("start-over");
    expect(find("two-scores")?.textContent).toContain("Your friend got 4 of 5.");
    expect(find("ask-a-friend-send")).toBeNull();

    await click("start-button");
    await settle(() => find("card") !== null);
    const picks = RIGHT.map((right, i) => (i < 2 ? right : 1 - right));
    await play(picks.slice(0, 4));
    // Four answers are not a score yet.
    expect(find("two-scores")?.textContent).toContain("Your friend got 4 of 5.");
    await play(picks.slice(4));
    expect(find("two-scores")?.textContent).toContain("You 2, your friend 4");
    await click("ask-a-friend-send");
    expect(friendScoreFrom(new URL(share.mock.calls[0][0].url).searchParams, PACK)).toBe(2);
  });

  it.each([
    ["the same cards", "one", "You 5, your friend 4"],
    ["cards that changed since", "two", "Your friend got 4 of 5."],
  ])("scores a saved game on %s", async (_, served, expected) => {
    packVersion = served;
    played(5, "one");
    await open(linkFor(4));
    expect(find("two-scores")?.textContent).toContain(expected);
    expect(find("ask-a-friend-send") !== null).toBe(served === "one");
  });
});
