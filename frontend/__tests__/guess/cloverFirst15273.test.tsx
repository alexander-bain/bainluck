/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import GuessPageClient from "@/app/guess/GuessPageClient";
import { NUDGE_AFTER_MS } from "@/app/guess/useCardOneNudge";
import { CLOVER_PICKS_AFTER_MS, cloverMark } from "@/app/guess/useCloverFirst";
import { resetAdPickForTests } from "@/lib/guess/adPick";
import { resetDailyFunnelAttributionForTests } from "@/lib/guess/dailyFunnelAttribution";
import { coinGuess } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { loadGame } from "@/lib/guess/storage";
import type { GamePack, SideCard, VersusCard } from "@/lib/guess/types";
import { CLOVER_FIRST_TEST, resetVersionsForTests } from "@/lib/guess/versions";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2025-11-18";
const AD = "/guess?utm_source=meta&utm_medium=paid&utm_campaign=made_up&utm_content=ad_a";
const versus = GUESS_PACK.cards.find((card) => card.kind === "versus");
const side = GUESS_PACK.cards.find((card) => card.kind === "side");
if (versus?.kind !== "versus" || side?.kind !== "side") throw new Error("The set has no card of each kind");
/** A day that opens on this card, where Pure Luck's own pick on it is `pick`. */
const opensOn = (first: VersusCard | SideCard, pick: number): GamePack => ({
  ...GUESS_PACK,
  id: DAY,
  code: `clover${first.kind}`,
  cards: [first, ...GUESS_PACK.cards.filter((card) => card !== first)],
  coinTaps: GUESS_PACK.cards.map((_, i) => (i === 0 ? pick : null)),
}) as GamePack;
const OPENER = {
  ...versus,
  id: "ad_question",
  prompt: "Which of the ad's two is more likely?",
  options: versus.options.map((option, place) => ({ ...option, label: `The ad's side ${place + 1}`, short: `Side ${place + 1}` })),
} as VersusCard;

const realFetch = globalThis.fetch;
const realScrollTo = window.scrollTo;
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot> | null = null;
let pack: GamePack;

const find = (testId: string) => host.querySelector<HTMLElement>(`[data-testid="${testId}"]`);
const words = () => find("clover-words")?.textContent ?? null;
const settle = async () => {
  for (let i = 0; i < 6; i++) await Promise.resolve();
};
const pass = async (ms: number) =>
  act(async () => {
    jest.advanceTimersByTime(ms);
    await settle();
  });
const tap = async (testId: string) => {
  await pass(1000);
  await act(async () => {
    find(testId)?.click();
    await settle();
  });
};
const counted = () =>
  jest
    .mocked(globalThis.fetch)
    .mock.calls.filter(([input]) => String(input).includes("/api/guess/versions/step"))
    .map(([, init]) => JSON.parse(String(init?.body)))
    .filter((sent) => sent.test === CLOVER_FIRST_TEST)
    .flatMap((sent) => sent.steps.map((step: string) => `${sent.version}:${step}`));
/** 0 draws the card as it is, 0.9 draws the clover that picks first. */
const draw = (roll: number) => jest.spyOn(Math, "random").mockReturnValue(roll);

async function open(address: string): Promise<void> {
  window.history.replaceState(null, "", address);
  root = createRoot(host);
  await act(async () => root?.render(<GuessPageClient />));
  const up = ["ad-opener", "card", "guess-home-container"];
  for (let i = 0; i < 35 && !up.some((id) => find(id)); i++) await pass(1);
}
async function close(): Promise<void> {
  if (root) await act(async () => root?.unmount());
  root = null;
}
function newPhone(): void {
  window.localStorage.clear();
  window.sessionStorage.clear();
  resetAdPickForTests();
  resetVersionsForTests();
  resetDailyFunnelAttributionForTests();
}

beforeEach(() => {
  jest.useFakeTimers({
    doNotFake: ["nextTick", "setImmediate", "clearImmediate", "queueMicrotask"],
    now: new Date(`${DAY}T19:00:00Z`),
  });
  newPhone();
  window.scrollTo = jest.fn();
  pack = opensOn(versus, 1);
  globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    const body = url.includes("/api/guess/openers/")
      ? { name: "boston", card: OPENER }
      : url.includes("/api/guess/today")
        ? { day: DAY, today_day: DAY, is_today: true, edition_code: pack.code, pack }
        : { entries: [] };
    return { ok: true, status: 200, json: async () => body } as unknown as Response;
  }) as typeof fetch;
  host = document.body.appendChild(document.createElement("div"));
});

afterEach(async () => {
  await close();
  host.remove();
  globalThis.fetch = realFetch;
  window.scrollTo = realScrollTo;
  window.localStorage.clear();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/");
  jest.useRealTimers();
  jest.restoreAllMocks();
});

describe("#15273: the clover picks first on an ad visitor's card 1", () => {
  it("picks a moment after the card comes up, says what its score will count, and leaves the answer to them", async () => {
    draw(0.9);
    await open(AD);
    expect(words()).toBe("Picking…");
    expect(find("clover-said")?.textContent).toBe("");
    await pass(CLOVER_PICKS_AFTER_MS);
    expect(words()).toBe(`I picked ${cloverMark(versus, 1)}. You?`);
    expect(find("clover-said")?.textContent).toBe(`Pure Luck picked: ${versus.options[1].short}. Your turn.`);
    expect(coinGuess(pack, 0)).toBe(1);
    // A tap on its words must not answer for the half underneath.
    await tap("between-halves");
    expect(find("reveal")).toBeNull();

    await tap("tap-0");
    expect(find("reveal")).not.toBeNull();
    expect(words()).toBeNull();
    expect(loadGame(pack)?.here[0].guesses[0]).toBe(0);
    expect(counted()).toEqual(["b:landing", "b:card_1"]);
    await tap("next-button");
    expect(find("card")).not.toBeNull();
    expect(words()).toBeNull();
  });

  it("leaves the card as it was for the other half, and counts them", async () => {
    draw(0);
    await open(AD);
    await pass(CLOVER_PICKS_AFTER_MS * 2);
    expect(words()).toBeNull();
    expect(find("clover-said")).toBeNull();
    expect(counted()).toEqual(["a:landing"]);
  });

  it.each([
    ["versus", 0],
    ["versus", 1],
    ["side", 0],
    ["side", 1],
  ] as const)("shows the sign that is on the answer it picked, on every look (%s, %s)", async (kind, pick) => {
    const first = kind === "versus" ? versus : side;
    pack = opensOn(first, pick);
    for (const look of ["a", "b", "c", "d"]) {
      newPhone();
      await open(`${AD}&look=${look}&clover=b`);
      await pass(CLOVER_PICKS_AFTER_MS);
      const mark = cloverMark(first, pick);
      expect(words()).toBe(`I picked ${mark}. You?`);
      expect(find(`tap-${pick}`)?.textContent).toContain(mark);
      expect(find(`tap-${1 - pick}`)?.textContent).not.toContain(mark);
      // One clover, also on the look that has its own.
      expect(find("card")?.querySelectorAll("[data-pose]")).toHaveLength(1);
      await close();
    }
    expect(counted()).toEqual([]);
  });

  it("names the place when both answers carry one sign", () => {
    const twins = { ...versus, options: versus.options.map((option) => ({ ...option, emoji: "🏆" })) } as VersusCard;
    expect(cloverMark(twins, 0)).toBe("the top one");
    expect(cloverMark(twins, 1)).toBe("the bottom one");
  });

  it("gives its place to the nudge once that is due", async () => {
    await open(`${AD}&look=a&clover=b&nudge=b`);
    await pass(CLOVER_PICKS_AFTER_MS);
    expect(words()).not.toBeNull();
    await pass(NUDGE_AFTER_MS);
    expect(words()).toBeNull();
    expect(find("nudge-words")).not.toBeNull();
  });

  it("isn't drawn for an ad with its own question, and never shows to anyone else", async () => {
    draw(0.9);
    await open(`${AD}&opener=boston`);
    expect(find("ad-opener")).not.toBeNull();
    await pass(CLOVER_PICKS_AFTER_MS);
    expect(words()).toBeNull();
    await tap("tap-0");
    await tap("ad-opener-play");
    expect(find("card")).not.toBeNull();
    await pass(CLOVER_PICKS_AFTER_MS);
    expect(words()).toBeNull();
    await close();

    newPhone();
    await open("/guess?from=start&clover=b");
    await pass(CLOVER_PICKS_AFTER_MS);
    expect(words()).toBeNull();
    expect(counted()).toEqual([]);
  });
});
