/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import GuessPageClient from "@/app/guess/GuessPageClient";
import { AD_OPENER_TIMEOUT_MS, adOpenerFrom, fetchAdOpener } from "@/lib/guess/adOpener";
import { resetDailyFunnelAttributionForTests } from "@/lib/guess/dailyFunnelAttribution";
import { FIRST_DAY_GROUP_STORE, resetFirstDayGroupForTests } from "@/lib/guess/firstDayGroup";
import { GUESS_PACK } from "@/lib/guess/pack";
import type { GamePack, VersusCard } from "@/lib/guess/types";
import { CARD_ONE_NUDGE_TEST, OPENER_SEND_TEST, resetVersionsForTests, SURPRISE_SEND_TEST } from "@/lib/guess/versions";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2025-11-18";
const AD = "utm_source=meta&utm_medium=paid&utm_campaign=made_up&utm_content=boston_ad";
const versus = GUESS_PACK.cards.find((card) => card.kind === "versus");
if (!versus || versus.kind !== "versus") throw new Error("The set has no card of two");
const PACK: GamePack = {
  ...GUESS_PACK,
  id: DAY,
  code: "opener",
  cards: [versus, ...GUESS_PACK.cards.filter((card) => card !== versus)],
};
const OPENER = {
  ...versus,
  id: "ad_boston",
  prompt: "Which is more likely?",
  context: "All four teams count, until June 30, 2030.",
  options: [
    { label: "A Boston team wins a championship", short: "Boston wins", emoji: "🏆", percent: 50 },
    { label: "Costco's hot dog combo costs more", short: "Costco", emoji: "🌭", percent: 26 },
  ],
} as VersusCard;

const realFetch = globalThis.fetch;
const realScrollTo = window.scrollTo;
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot> | null = null;
/** What the server says when it is asked for the ad's question. */
let opener: () => Promise<Response>;

const reply = (status: number, body: unknown = {}) =>
  ({ ok: status < 300, status, json: async () => body }) as unknown as Response;
const find = (testId: string) => host.querySelector<HTMLElement>(`[data-testid="${testId}"]`);
const settle = async () => {
  for (let i = 0; i < 6; i++) await Promise.resolve();
};
const calls = (path: string) =>
  jest.mocked(globalThis.fetch).mock.calls.filter(([input]) => String(input).includes(path));
const steps = () =>
  calls("/api/guess/funnel/event").map(([, init]) => {
    const { step, utm_content } = JSON.parse(String(init?.body));
    return `${step}:${utm_content}`;
  });

const testsDrawn = () => [
  ...new Set(calls("/api/guess/versions/step").map(([, init]) => JSON.parse(String(init?.body)).test as string)),
];

async function open(address: string): Promise<void> {
  if (root) await act(async () => root?.unmount());
  resetDailyFunnelAttributionForTests();
  resetFirstDayGroupForTests();
  resetVersionsForTests();
  window.history.replaceState(null, "", address);
  root = createRoot(host);
  await act(async () => root?.render(<GuessPageClient />));
  for (let i = 0; i < 35 && !["ad-opener", "card", "guess-home-container"].some((id) => find(id)); i++) {
    await act(settle);
  }
}
/** A screen that has just come up takes no taps for a moment. */
async function tap(testId: string): Promise<void> {
  jest.setSystemTime(Date.now() + 1000);
  await act(async () => find(testId)?.click());
}

beforeEach(() => {
  jest.useFakeTimers({
    doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "queueMicrotask"],
    now: new Date(`${DAY}T19:00:00Z`),
  });
  window.localStorage.clear();
  window.sessionStorage.clear();
  window.scrollTo = jest.fn();
  opener = async () => reply(200, { name: "boston", card: OPENER });
  globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes("/api/guess/openers/")) return opener();
    if (url.includes("/api/guess/today")) {
      return reply(200, { day: DAY, today_day: DAY, is_today: true, edition_code: PACK.code, pack: PACK });
    }
    return reply(200, { entries: [] });
  }) as typeof fetch;
  host = document.body.appendChild(document.createElement("div"));
});

afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  root = null;
  host.remove();
  globalThis.fetch = realFetch;
  window.scrollTo = realScrollTo;
  window.localStorage.clear();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/");
  jest.useRealTimers();
  jest.restoreAllMocks();
});

describe("#15273: an ad's own question comes before the day's cards", () => {
  it("asks the ad's question, says it doesn't count, then plays the day's cards from card 1", async () => {
    await open(`/guess?${AD}&opener=boston`);
    expect(find("prompt")?.textContent).toBe("Which is more likely? Tap one.");
    expect(find("tap-0")?.getAttribute("aria-label")).toBe(OPENER.options[0].label);
    expect(find("ad-visitor-identity")?.textContent).toContain(`${PACK.perRound + 1} quick guesses, then your score`);
    expect(host.textContent).not.toContain("50%");

    await tap("tap-0");
    expect(find("ad-opener-verdict")?.textContent).toContain("Good guess!");
    expect(host.textContent).toContain("50%");
    expect(host.textContent).toContain("26%");
    expect(find("context")?.textContent).toBe(OPENER.context);
    expect(find("ad-opener-warm-up")?.textContent).toContain("Your score starts on the next card");

    await tap("ad-opener-play");
    expect(find("card")?.textContent).toContain(versus.options[0].label);
    expect(find("ad-visitor-identity")?.textContent).toContain(`${PACK.perRound} quick guesses, then your score`);
  });

  it("counts the visit and that first answer once, under the ad's own tag", async () => {
    await open(`/guess?${AD}&opener=boston`);
    await tap("tap-1");
    expect(find("ad-opener-verdict")?.textContent).toContain("Not this time");
    await tap("ad-opener-play");
    await tap("tap-0");
    expect(find("reveal")).not.toBeNull();
    expect(steps()).toEqual(["landing:boston_ad", "card_1_tap:boston_ad", "card_1:boston_ad"]);
    expect(JSON.parse(window.localStorage.getItem(FIRST_DAY_GROUP_STORE) ?? "{}").reached).toBe("card_1");
    // They are in no test of how card 1 looks, which would count them beside other ads' visitors.
    expect(testsDrawn()).toEqual([SURPRISE_SEND_TEST, OPENER_SEND_TEST, CARD_ONE_NUDGE_TEST]);
  });

  it("doesn't ask again once it is answered, and still leaves them out of the card 1 test", async () => {
    await open(`/guess?${AD}&opener=boston`);
    await tap("tap-0");
    await open(`/guess?${AD}&opener=boston`);
    expect(find("ad-opener")).toBeNull();
    expect(find("card")?.textContent).toContain(versus.options[0].label);
    expect(calls("/api/guess/openers/")).toHaveLength(1);
    expect(testsDrawn()).toEqual([SURPRISE_SEND_TEST, OPENER_SEND_TEST, CARD_ONE_NUDGE_TEST]);
  });

  it.each([
    ["has no such question", async () => reply(404)],
    ["can't be reached", async () => Promise.reject(new TypeError("offline"))],
    ["sends something else", async () => reply(200, { card: { kind: "versus", prompt: "?", options: [] } })],
  ])("starts on the day's card 1 when the server %s", async (_, answer) => {
    opener = answer;
    await open(`/guess?${AD}&opener=boston`);
    expect(find("ad-opener")).toBeNull();
    expect(find("card")?.textContent).toContain(versus.options[0].label);
  });

  it.each([
    ["in the same order", versus.options],
    ["with its sides swapped", [versus.options[1], versus.options[0]]],
  ])("starts on card 1 when card 1 asks the ad's question itself, %s", async (_, options) => {
    opener = async () => reply(200, { name: "boston", card: { ...OPENER, options } });
    await open(`/guess?${AD}&opener=boston`);
    expect(calls("/api/guess/openers/")).toHaveLength(1);
    expect(find("ad-opener")).toBeNull();
    expect(find("card")?.textContent).toContain(versus.options[0].label);
  });

  it("changes nothing for a link without it, and nothing for one that is no ad's", async () => {
    await open(`/guess?${AD}`);
    expect(find("card")).not.toBeNull();
    window.localStorage.clear();
    await open("/guess?from=start&opener=boston");
    expect(find("ad-opener")).toBeNull();
    expect(calls("/api/guess/openers/")).toHaveLength(0);
  });

  it("leaves a game that has begun where it is", async () => {
    await open(`/guess?${AD}`);
    await tap("tap-0");
    expect(find("reveal") ?? find("card")).not.toBeNull();
    await open(`/guess?${AD}&opener=boston`);
    expect(find("ad-opener")).toBeNull();
  });
});

describe("#15273: the name of an ad's question", () => {
  it.each([
    [`${AD}&opener=boston`, "boston"],
    [`${AD}&opener=Boston`, null],
    [`${AD}&opener=../today`, null],
    [AD, null],
    ["utm_source=meta&opener=boston", null],
  ])("reads %s as %s", (query, name) => {
    expect(adOpenerFrom(new URLSearchParams(query))).toBe(name);
  });

  it("gives up on a slow answer", async () => {
    jest.useRealTimers();
    jest.useFakeTimers();
    opener = () => new Promise(() => {});
    const asked = fetchAdOpener("boston");
    await jest.advanceTimersByTimeAsync(AD_OPENER_TIMEOUT_MS + 1);
    await expect(asked).resolves.toBeNull();
  });
});
