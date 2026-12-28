/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import { pureLuckLine } from "@/app/guess/FiveCardResult";
import GuessPageClient from "@/app/guess/GuessPageClient";
import { resetDailyFunnelAttributionForTests } from "@/lib/guess/dailyFunnelAttribution";
import { coinEntry, emptyEntry, stepScore } from "@/lib/guess/engine";
import { decodeGroup } from "@/lib/guess/link";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2025-11-18";
const PACK: GamePack = { ...GUESS_PACK, id: DAY, code: "p15273five" };
const AD = "/guess?utm_source=meta&utm_medium=paid_social&utm_campaign=made_up&utm_content=card_1";
const PLAIN = "/guess?from=start";

/** The score for tapping the first choice on all five cards. */
const FIRST_CHOICES = { ...emptyEntry(PACK, "You", "here"), guesses: PACK.cards.map((_, i) => (i < 5 ? 0 : null)) };
const RIGHT = stepScore(PACK, FIRST_CHOICES, 0).right;
const PURE_LUCK = stepScore(PACK, coinEntry(PACK), 0).right;
const SHARE_TEXT = `I got ${RIGHT} of 5 on Oddly Fun. Can you beat me?`;

function reply(status: number, body: unknown): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as unknown as Response;
}

describe("#15273: five cards are a whole game for someone who came from a paid ad", () => {
  const realFetch = globalThis.fetch;
  const realScrollTo = window.scrollTo;
  const realShare = (navigator as { share?: unknown }).share;
  const realClipboard = (navigator as { clipboard?: unknown }).clipboard;
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot> | null = null;

  const find = (testId: string) => host.querySelector<HTMLElement>(`[data-testid="${testId}"]`);

  async function settle(done: () => boolean): Promise<void> {
    for (let i = 0; i < 35 && !done(); i++) {
      await act(async () => {
        await Promise.resolve();
        await Promise.resolve();
        await Promise.resolve();
      });
    }
  }

  async function click(el: HTMLElement | null): Promise<void> {
    if (!el) throw new Error("Nothing to click");
    await act(async () => el.click());
  }

  async function open(address: string): Promise<void> {
    window.history.replaceState(null, "", address);
    root = createRoot(host);
    await act(async () => root?.render(<GuessPageClient />));
    await settle(() => ["card", "guess-home-container"].some((id) => find(id) !== null));
  }

  async function close(): Promise<void> {
    await act(async () => root?.unmount());
    root = null;
  }

  /** Tap the first choice on the card in play and wait for its result. */
  async function answer(): Promise<void> {
    await click(find("tap-0"));
    if (find("lock-button")) await click(find("lock-button"));
    jest.setSystemTime(Date.now() + 1000);
  }

  /** Answer cards until the last one's result is up. */
  async function play(cards: number): Promise<void> {
    for (let i = 0; i < cards; i++) {
      if (i > 0) await click(find("next-button"));
      await answer();
    }
  }

  function counted(): { step: string; utm_source: string; utm_content: string }[] {
    return jest
      .mocked(globalThis.fetch)
      .mock.calls.filter(([input]) => String(input).includes("/api/guess/funnel/event"))
      .map(([, init]) => JSON.parse(String(init?.body)));
  }
  const steps = () => counted().map((event) => event.step);

  function setSharing(share: unknown, clipboard: unknown): void {
    Object.defineProperty(navigator, "share", { configurable: true, value: share });
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: clipboard });
  }

  beforeEach(() => {
    jest.useFakeTimers({
      doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "queueMicrotask"],
      now: new Date("2025-11-18T19:00:00Z"),
    });
    window.localStorage.clear();
    window.sessionStorage.clear();
    resetDailyFunnelAttributionForTests();
    saveBetCheckAnswer("no");
    window.scrollTo = jest.fn();
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) =>
      String(input).includes("/api/guess/today")
        ? reply(200, { day: DAY, today_day: DAY, is_today: true, edition_code: PACK.code, pack: PACK })
        : reply(200, { entries: [] }),
    ) as typeof fetch;
    host = document.body.appendChild(document.createElement("div"));
  });

  afterEach(async () => {
    if (root) await close();
    host.remove();
    globalThis.fetch = realFetch;
    window.scrollTo = realScrollTo;
    setSharing(realShare, realClipboard);
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.replaceState(null, "", "/");
    jest.useRealTimers();
  });

  it("gives an ad visitor a score after five cards, and the other ten as a bonus", async () => {
    await open(AD);
    await play(5);
    expect(find("next-button")?.textContent).toBe("See your score");
    expect(steps()).not.toContain("five_card_result");

    await click(find("next-button"));
    expect(find("five-card-score")?.textContent).toBe(`You got ${RIGHT} of 5`);
    expect(find("five-card-pure-luck")?.textContent).toBe(pureLuckLine(RIGHT, PURE_LUCK));
    expect(host.querySelectorAll('[data-testid^="five-card-mark-"]')).toHaveLength(5);
    expect(host.querySelectorAll('[aria-label$=": right"]')).toHaveLength(RIGHT);
    expect(find("five-card-share-share")?.textContent).toBe("Challenge a friend");
    expect(find("step-headline")).toBeNull();
    expect(host.querySelector('[data-testid^="return-"]')).toBeNull();
    expect(host.textContent).not.toContain("cards to go");
    expect(find("five-card-result")?.textContent).not.toMatch(/\b(bet|odds|books?|bookmakers?|markets?)\b/i);
    // Five cards are not a finish.
    expect(steps()).toEqual(["landing", "card_1_tap", "card_1", "card_5", "five_card_result"]);

    expect(find("round-button")?.textContent).toBe("Play 10 bonus cards");
    await click(find("round-button"));
    expect(find("prompt")?.textContent).toBe(PACK.cards[5].prompt);

    // From here the game is the one everybody plays.
    await play(5);
    expect(find("next-button")?.textContent).toBe("See how Medium went");
    await click(find("next-button"));
    expect(find("five-card-result")).toBeNull();
    expect(find("step-headline")?.textContent).toContain("5 cards to go.");
    expect(steps().filter((step) => step === "five_card_result")).toHaveLength(1);
    expect(steps()).not.toContain("card_15_finish");
  });

  it("brings the score back, without counting it again, when an ad visitor reopens the game", async () => {
    await open(AD);
    await play(5);
    await click(find("next-button"));
    await close();

    await open("/guess");
    await click(find("carry-on"));
    expect(find("five-card-score")?.textContent).toBe(`You got ${RIGHT} of 5`);
    expect(steps().filter((step) => step === "five_card_result")).toHaveLength(1);
  });

  it("leaves everyone else's fifth card and step screen as they were", async () => {
    await open(PLAIN);
    await play(5);
    expect(find("next-button")?.textContent).toBe("See how Easy went");
    await click(find("next-button"));
    expect(find("five-card-result")).toBeNull();
    expect(find("five-card-share")).toBeNull();
    expect(find("step-headline")?.textContent).toContain("10 cards to go.");
    expect(find("round-button")?.textContent).toBe("On to Medium");
    expect(steps()).toEqual(["landing", "card_1_tap", "card_1", "card_5"]);
  });

  it("sends the score with a link to the same cards, and counts only a share that went out", async () => {
    const share = jest
      .fn()
      .mockRejectedValueOnce(Object.assign(new Error("closed"), { name: "AbortError" }))
      .mockResolvedValue(undefined);
    setSharing(share, undefined);
    await open(AD);
    await play(5);
    await click(find("next-button"));

    await click(find("five-card-share-share"));
    expect(steps()).not.toContain("five_card_share");

    await click(find("five-card-share-share"));
    await settle(() => find("five-card-share-sent") !== null);
    expect(steps().filter((step) => step === "five_card_share")).toHaveLength(1);
    expect(counted().at(-1)).toMatchObject({ step: "five_card_share", utm_source: "meta", utm_content: "card_1" });

    const sent = share.mock.calls[1][0] as { text: string; url: string };
    expect(sent.text).toBe(SHARE_TEXT);
    const link = new URL(sent.url);
    expect(link.pathname).toBe("/guess");
    expect(link.searchParams.get("day")).toBe(DAY);
    expect(link.searchParams.get("utm_source")).toBe("share");
    expect(link.searchParams.get("utm_medium")).toBe("web");
    expect(link.searchParams.get("utm_content")).toBe("five_card");
    // Nobody typed a name, so no answers travel and the screen does not say they do.
    expect(decodeGroup(PACK, link.hash).ok).toBe(false);
    expect(find("five-card-share-note")?.textContent).toBe("They get the same cards.");
  });

  it("copies the message where there is no share sheet, as in an app's own browser", async () => {
    const writeText = jest.fn().mockRejectedValueOnce(new Error("blocked")).mockResolvedValue(undefined);
    setSharing(undefined, { writeText });
    await open(AD);
    await play(5);
    await click(find("next-button"));

    await click(find("five-card-share-share"));
    await settle(() => (find("five-card-share")?.textContent ?? "").includes("Copying is blocked here."));
    expect(find("five-card-share")?.querySelector("input")?.value).toContain("utm_content=five_card");
    expect(steps()).not.toContain("five_card_share");

    await click(find("five-card-share-share"));
    await settle(() => steps().includes("five_card_share"));
    expect(find("five-card-share-share")?.textContent).toBe("Copied. Now paste it to a friend");
    expect(writeText).toHaveBeenLastCalledWith(expect.stringContaining(`${SHARE_TEXT}\nhttps://`));
  });

  it("counts a friend who opens that link on a row of their own, on the usual first screen", async () => {
    await open(`/guess?c=invite&day=${DAY}&utm_content=five_card&utm_source=share&utm_medium=web&utm_campaign=game`);
    expect(find("guess-home-container")).not.toBeNull();
    expect(counted()).toEqual([
      expect.objectContaining({ step: "landing", utm_source: "share", utm_medium: "web", utm_content: "five_card" }),
    ]);
  });

  test.each([
    [4, 2, "You beat Pure Luck, the pretend player that picks at random. It got 2."],
    [2, 2, "You tied Pure Luck, the pretend player that picks at random."],
    [1, 3, "Pure Luck, the pretend player that picks at random, got 3."],
  ])("%s against %s says who did better", (mine, pureLuck, line) => {
    expect(pureLuckLine(mine, pureLuck)).toBe(line);
  });
});
