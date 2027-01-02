/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import GuessPageClient from "@/app/guess/GuessPageClient";
import { askedOpenerFrom, openerShareUrl } from "@/lib/guess/adOpener";
import { resetDailyFunnelAttributionForTests } from "@/lib/guess/dailyFunnelAttribution";
import { fullGuess } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { buildGuessShareImageUrl, buildGuessShareMetadata, openerNameFromLink } from "@/lib/guess/sharePreview";
import { saveGame } from "@/lib/guess/storage";
import type { GamePack, VersusCard } from "@/lib/guess/types";
import { OPENER_SEND_TEST, resetVersionsForTests, SURPRISE_SEND_TEST } from "@/lib/guess/versions";
import { resetGreetingForTests } from "@/lib/guess/yesterday";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2025-11-18";
const PACK: GamePack = { ...GUESS_PACK, id: DAY, code: "p15273riv" };
const AD = "/guess?utm_source=meta&utm_medium=paid&utm_campaign=made_up&utm_content=boston_ad&opener=boston";
const versus = GUESS_PACK.cards.find((card) => card.kind === "versus") as VersusCard;
/** The first answer is the right one. */
const OPENER: VersusCard = {
  ...versus,
  id: "ad_boston",
  prompt: "Which is more likely?",
  short: "A Boston team wins a title, or Costco's hot dog costs more",
  context: "All four teams count, until June 30, 2030.",
  options: [
    { label: "A Boston team wins a championship", short: "Boston wins", emoji: "🏆", percent: 50 },
    { label: "Costco's hot dog combo costs more", short: "Costco", emoji: "🌭", percent: 26 },
  ],
};
const linkFrom = (pick: number) => {
  const { pathname, search } = new URL(openerShareUrl("boston", pick, "ask_rival"));
  return `${pathname}${search}`;
};

describe("#15273: what a link to an ad's question holds", () => {
  it("names the question and the answer tapped, and is read only when it is whole", () => {
    const params = new URL(openerShareUrl("boston", 1, "ask_rival")).searchParams;
    expect(askedOpenerFrom(params)).toEqual({ name: "boston", pick: 1 });
    expect(params.get("utm_content")).toBe("ask_rival");
    for (const [key, value] of [["ask", "2"], ["ask", ""], ["opener", "../x"], ["c", "other"], ["day", DAY], ["group", "abc"], ["utm_medium", "paid"]]) {
      const broken = new URLSearchParams(params);
      broken.set(key, value);
      expect(askedOpenerFrom(broken)).toBeNull();
    }
  });

  it("previews the question, without the answer or the sender's pick", () => {
    const { search } = new URL(openerShareUrl("boston", 0, "ask_rival"));
    const params = Object.fromEntries(new URLSearchParams(search));
    expect(openerNameFromLink(params)).toBe("boston");
    const meta = buildGuessShareMetadata({
      pack: PACK,
      rawC: params.c,
      rawAsk: params.ask,
      rawOpener: params.opener,
      rawUtmContent: params.utm_content,
      openerCard: OPENER,
    });
    expect(meta.openGraph?.title).toBe("Which is more likely? A Boston team wins a title, or Costco's hot dog costs more.");
    const image = buildGuessShareImageUrl({ challenge: { name: null, score: null }, opener: "boston" });
    expect(image).toBe("/guess/share-image?q=1&opener=boston");
    expect(JSON.stringify(meta.openGraph)).toContain(image);
    expect(JSON.stringify([meta.openGraph?.title, meta.openGraph?.description])).not.toMatch(/50|26|said/);
    expect(String(meta.alternates?.canonical)).toContain("opener=boston&ask=0");
  });
});

describe("#15273: sending an ad's question to the other side, and the friend who opens it", () => {
  const realFetch = globalThis.fetch;
  const realScrollTo = window.scrollTo;
  const realShare = (navigator as { share?: unknown }).share;
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot> | null = null;
  let share: jest.Mock;
  let openerWorks: boolean;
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
    if (root) await act(async () => root?.unmount());
    resetVersionsForTests();
    resetDailyFunnelAttributionForTests();
    resetGreetingForTests();
    window.history.replaceState(null, "", address);
    root = createRoot(host);
    await act(async () => root?.render(<GuessPageClient />));
    await settle(() => ["ad-opener", "ad-opener-answered", "card", "guess-home-container"].some((id) => find(id) !== null));
  }

  const bodies = (path: string) =>
    jest
      .mocked(globalThis.fetch)
      .mock.calls.filter(([input]) => String(input).includes(path))
      .map(([, init]) => JSON.parse(String(init?.body)));
  const steps = (): string[] => bodies("/api/guess/funnel/event").map((sent) => `${sent.step}:${sent.utm_content}`);

  beforeEach(() => {
    jest.useFakeTimers({
      doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "queueMicrotask"],
      now: new Date(`${DAY}T19:00:00Z`),
    });
    window.localStorage.clear();
    window.sessionStorage.clear();
    openerWorks = true;
    window.scrollTo = jest.fn();
    share = jest.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "share", { configurable: true, value: share });
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const ok = !url.includes("/api/guess/openers/") || openerWorks;
      const body = url.includes("/api/guess/today")
        ? { day: DAY, today_day: DAY, is_today: true, edition_code: PACK.code, pack: PACK }
        : url.includes("/api/guess/openers/")
          ? { name: "boston", card: OPENER }
          : { entries: [] };
      return { ok, status: ok ? 200 : 404, json: async () => body } as unknown as Response;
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

  it("asks a rival, for half of the ad's visitors", async () => {
    jest.spyOn(Math, "random").mockReturnValue(0.9);
    await open(AD);
    await click("tap-1");
    expect(find("send-row-button")?.textContent).toBe("Ask a Yankees fan");
    expect(find("next-button-sticky")?.contains(find("ad-opener-play"))).toBe(true);
    await click("send-row-button");
    await settle(() => find("send-row-button")?.textContent === "Sent");
    const { text, url } = share.mock.calls[0][0];
    expect(text).toMatch(/^One for a Yankees fan: Which is more likely\? /);
    expect(text).toMatch(/ I said .+ What do you think\?$/);
    expect(text).not.toMatch(/\d+\s*%/);
    expect(askedOpenerFrom(new URL(url).searchParams)).toEqual({ name: "boston", pick: 1 });
    await settle(() => bodies("/api/guess/versions/step").some((sent) => sent.steps.includes("rival_share")));
    const counted = bodies("/api/guess/versions/step").filter((sent) => sent.steps.includes("rival_share"));
    expect(counted.map((sent) => [sent.test, sent.version])).toEqual([[OPENER_SEND_TEST, "b"]]);
    // The card a surprise sends is another test's step.
    expect(bodies("/api/guess/versions/step").flatMap((sent) => sent.steps)).not.toContain("question_share");
    expect(steps()).toContain("question_share:boston_ad");
  });

  it.each([
    ["the ad's question, then a card", true],
    ["a card alone", false],
  ])("counts each test's own send when one page sends %s", async (_, sendsOpener) => {
    jest.spyOn(Math, "random").mockReturnValue(0.9);
    await open(AD);
    await click("tap-1");
    if (sendsOpener) {
      await click("send-row-button");
      await settle(() => find("send-row-button")?.textContent === "Sent");
    }
    await click("ad-opener-play");
    await settle(() => find("card") !== null);
    // Card 1 missed by enough to surprise.
    await click(`tap-${1 - fullGuess(PACK.cards[0])}`);
    if (find("lock-button")) await click("lock-button");
    await click("send-row-button");
    await settle(() => bodies("/api/guess/versions/step").some((sent) => sent.steps.includes("question_share")));
    const sends = bodies("/api/guess/versions/step").flatMap((sent) =>
      sent.steps.filter((step: string) => step.endsWith("_share")).map((step: string) => `${sent.test}:${step}`),
    );
    expect(sends.sort()).toEqual([
      `${SURPRISE_SEND_TEST}:question_share`,
      ...(sendsOpener ? [`${OPENER_SEND_TEST}:rival_share`] : []),
    ]);
    // The page's own funnel counts one send, however many there were.
    expect(steps().filter((step) => step.startsWith("question_share"))).toHaveLength(1);
  });

  it("leaves the other half with the one button", async () => {
    jest.spyOn(Math, "random").mockReturnValue(0);
    await open(AD);
    await click("tap-1");
    expect(find("send-row-button")).toBeNull();
    expect(find("ad-opener-play")).not.toBeNull();
  });

  it("never says which side the sender took before the friend has answered", async () => {
    const screens: string[] = [];
    for (const pick of [0, 1]) {
      await open(linkFrom(pick));
      expect(find("friend-ask")?.textContent).toContain("Your friend made a call on this one. What's yours?");
      screens.push(host.innerHTML);
      await act(async () => root?.unmount());
      root = null;
      window.sessionStorage.clear();
    }
    expect(screens[0]).toBe(screens[1]);
  });

  it("opens the friend on the question, compares, and goes on to card 1 with no first screen", async () => {
    await open(linkFrom(1));
    expect(find("friend-ask")?.textContent).toContain("Your friend made a call on this one. What's yours?");
    expect(host.textContent).not.toContain("50%");
    expect(find("ad-visitor-identity")).toBeNull();
    await click("tap-0");
    expect(find("friend-compare")?.textContent).toBe("You got it. Your friend didn't.");
    expect(steps()).toEqual(["landing:ask_rival", "card_1_tap:ask_rival", "card_1:ask_rival"]);

    await click("send-row-button");
    const passedOn = new URL(share.mock.calls[0][0].url).searchParams;
    expect(askedOpenerFrom(passedOn)).toEqual({ name: "boston", pick: 0 });
    expect(passedOn.get("utm_content")).toBe("ask_rival_passed_on");

    await click("ad-opener-play");
    await settle(() => find("card") !== null);
    expect(find("prompt")?.textContent).toContain(PACK.cards[0].prompt);
    expect(find("bet-check-gate")).toBeNull();
    expect(bodies("/api/guess/versions/step")).toEqual([]);
  });

  // The greeting for someone back from yesterday (#17005) is an ad visitor's alone.
  it.each([
    ["an ad visitor", AD, 1],
    ["a friend", linkFrom(1), 0],
  ])("looks back at yesterday's game for %s who played it", async (_, address, looks) => {
    const yesterday = "2025-11-17";
    saveGame({
      packId: yesterday,
      phase: "round",
      index: 4,
      turn: 0,
      here: [
        {
          name: "You",
          guesses: PACK.cards.map((_card, i) => (i < 5 ? 0 : null)),
          ratings: PACK.cards.map(() => 0),
          good: PACK.cards.map(() => false),
          times: PACK.steps.map(() => 10),
          fun: 0,
          from: "here",
        },
      ],
      link: [],
    });
    const looked = () => jest.mocked(globalThis.fetch).mock.calls.filter(([input]) => String(input).endsWith(`?day=${yesterday}`));
    await open(address);
    await settle(() => looked().length > 0);
    expect(find("ad-opener")).not.toBeNull();
    expect(find("friend-ask") === null).toBe(looks === 1);
    await click("tap-0");
    await click("ad-opener-play");
    await settle(() => find("card") !== null);
    expect(looked()).toHaveLength(looks);
  });

  it("shows how they compared, and asks nothing twice, when the link is opened again", async () => {
    await open(linkFrom(1));
    await click("tap-0");
    await open(linkFrom(1));
    expect(find("ad-opener")).toBeNull();
    expect(find("friend-compare")?.textContent).toBe("You got it. Your friend didn't.");
    expect(steps().at(-1)).toBe("landing:one_question_back");
    // Once the day's game has begun, both answers stand above it.
    await click("ad-opener-play");
    await settle(() => find("card") !== null);
    await click("tap-0");
    if (find("lock-button")) await click("lock-button");
    await open(linkFrom(1));
    expect(find("ad-opener-answered")).toBeNull();
    expect(find("friend-already-answered")?.textContent).toContain("You got it. Your friend didn't.");
  });

  it("opens the usual first screen when the question can't be asked now", async () => {
    openerWorks = false;
    await open(linkFrom(1));
    expect(find("ad-opener")).toBeNull();
    expect(find("guess-home-container")).not.toBeNull();
  });
});
