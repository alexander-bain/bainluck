/** @jest-environment jsdom */
import { readFileSync } from "node:fs";
import path from "node:path";
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import GuessPageClient from "@/app/guess/GuessPageClient";
import { _resetFunnelQueueForTest, flushFunnelCounts } from "@/lib/funnelCount";
import { adPickFor, inAdSearch, resetAdPickForTests, sideName } from "@/lib/guess/adPick";
import { resetDailyFunnelAttributionForTests } from "@/lib/guess/dailyFunnelAttribution";
import { FIRST_DAY_GROUP_STORE, resetFirstDayGroupForTests } from "@/lib/guess/firstDayGroup";
import { GUESS_PACK } from "@/lib/guess/pack";
import { loadGame } from "@/lib/guess/storage";
import type { GamePack, VersusCard } from "@/lib/guess/types";
import { OPENER_SEND_TEST, resetVersionsForTests, SURPRISE_SEND_TEST } from "@/lib/guess/versions";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2025-11-18";
const AD = "utm_source=meta&utm_medium=paid&utm_campaign=made_up&utm_content=two_sides";
const versus = GUESS_PACK.cards.find((card) => card.kind === "versus");
if (!versus || versus.kind !== "versus") throw new Error("The set has no card of two");
const LEAD = {
  ...versus,
  options: [
    { ...versus.options[0], label: "The Bears reach the Super Bowl", short: "Bears reach the Super Bowl", percent: 30 },
    { ...versus.options[1], label: "People land on Mars before the train", short: "Mars before the train", percent: 12 },
  ],
} as VersusCard;
const packWith = (first: VersusCard): GamePack => ({
  ...GUESS_PACK,
  id: DAY,
  code: "adpick",
  cards: [first, ...GUESS_PACK.cards.filter((card) => card !== versus)],
});
const OPENER = {
  ...versus,
  id: "ad_celtics",
  prompt: "Which is more likely?",
  options: [
    { label: "The Celtics win the East", short: "Celtics win the East", emoji: "☘️", percent: 20 },
    { label: "Tesla delivers a Roadster", short: "Tesla delivers a Roadster", emoji: "🚗", percent: 41 },
  ],
} as VersusCard;
const BEARS = "pick=bears-reach-the-super-bowl&over=mars-before-the-train";
const MARS = "pick=mars-before-the-train&over=bears-reach-the-super-bowl";
const TESLA = "pick=tesla-delivers-a-roadster&over=celtics-win-the-east";

const realFetch = globalThis.fetch;
const realScrollTo = window.scrollTo;
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot> | null = null;
let pack: GamePack;
let opener: () => Promise<Response>;

const reply = (status: number, body: unknown = {}) =>
  ({ ok: status < 300, status, json: async () => body }) as unknown as Response;
const find = (testId: string) => host.querySelector<HTMLElement>(`[data-testid="${testId}"]`);
const settle = async () => {
  for (let i = 0; i < 6; i++) await Promise.resolve();
};
const calls = (url: string) =>
  jest.mocked(globalThis.fetch).mock.calls.filter(([input]) => String(input).includes(url));
const steps = () =>
  calls("/api/guess/funnel/event").map(([, init]) => {
    const { step, utm_content } = JSON.parse(String(init?.body));
    return `${step}:${utm_content}`;
  });
/** Each side-by-side test this visit is counted in, and the row it is counted on. */
const testsDrawn = () => [
  ...new Set(
    calls("/api/guess/versions/step").map(([, init]) => {
      const { test, utm_content } = JSON.parse(String(init?.body));
      return `${test}:${utm_content}`;
    }),
  ),
];
/** Everything the general step counter has sent, with what still waited to go. */
const gameSteps = async (): Promise<string[]> => {
  await act(async () => flushFunnelCounts());
  return calls("/api/funnel/count").flatMap(([, init]) => {
    const body = JSON.parse(String(init?.body));
    return (body.items ?? [body]).map((item: { step: string }) => item.step);
  });
};
const firstDay = () => JSON.parse(window.localStorage.getItem(FIRST_DAY_GROUP_STORE) ?? "{}");

/** A new page load. The tab keeps what it stored, unless the test clears it. */
async function open(address: string): Promise<void> {
  if (root) await act(async () => root?.unmount());
  resetAdPickForTests();
  resetDailyFunnelAttributionForTests();
  resetFirstDayGroupForTests();
  resetVersionsForTests();
  window.history.replaceState(null, "", address);
  root = createRoot(host);
  await act(async () => root?.render(<GuessPageClient />));
  const up = ["ad-opener", "ad-opener-answered", "card", "reveal", "guess-home-container"];
  for (let i = 0; i < 35 && !up.some((id) => find(id)); i++) await act(settle);
}
/** A screen that has just come up takes no taps for a moment. */
async function tap(testId: string): Promise<void> {
  jest.setSystemTime(Date.now() + 1000);
  await act(async () => find(testId)?.click());
}

/** The browser is full: only the tab's own store takes anything. Returns what makes room again. */
function fillLocalStorage(): () => void {
  const setItem = Storage.prototype.setItem;
  const full = jest.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, key: string, value: string) {
    if (this === window.localStorage) throw new DOMException("full", "QuotaExceededError");
    setItem.call(this, key, value);
  });
  return () => full.mockRestore();
}

beforeEach(() => {
  jest.useFakeTimers({
    doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "queueMicrotask"],
    now: new Date(`${DAY}T19:00:00Z`),
  });
  window.localStorage.clear();
  window.sessionStorage.clear();
  _resetFunnelQueueForTest();
  window.scrollTo = jest.fn();
  pack = packWith(LEAD);
  opener = async () => reply(200, { name: "celtics", card: OPENER });
  globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes("/api/guess/openers/")) return opener();
    if (url.includes("/api/guess/today")) {
      return reply(200, { day: DAY, today_day: DAY, is_today: true, edition_code: pack.code, pack });
    }
    return reply(200, { entries: [] });
  }) as typeof fetch;
  host = document.body.appendChild(document.createElement("div"));
});

afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  root = null;
  host.remove();
  resetAdPickForTests();
  globalThis.fetch = realFetch;
  window.scrollTo = realScrollTo;
  window.localStorage.clear();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/");
  jest.useRealTimers();
  jest.restoreAllMocks();
});

describe("#15273: tapping a side of an ad answers card 1", () => {
  it("opens on the result of the side tapped, then goes on to card 2", async () => {
    await open(`/guess?${AD}&${MARS}`);
    expect(find("card")).toBeNull();
    expect(find("reveal")?.textContent).toContain("In the ad you picked “Mars before the train”.");
    expect(find("kept-answer-note")).toBeNull();
    // Whether they were right stands at the top, once, where a short phone shows it.
    expect(find("reveal-verdict-miss")?.textContent).toBe("Not this time.");
    expect(find("tap-note")).toBeNull();
    expect(find("ad-visitor-identity")?.textContent).toContain(`${pack.perRound - 1} more quick guesses, then your score`);
    expect(find("ad-visitor-identity")?.textContent).toContain("Not gambling");
    expect(loadGame(pack)?.here[0]?.guesses[0]).toBe(1);

    await tap("next-button");
    expect(find("reveal")).toBeNull();
    expect(find("card")?.textContent).toContain(pack.cards[1].prompt);
    expect(find("no-betting-note")).not.toBeNull();
  });

  it("counts the visit on a row of its own, and never as an answer given on the page", async () => {
    await open(`/guess?${AD}&${BEARS}`);
    expect(steps()).toEqual(["landing:two_sides_in_ad"]);
    expect(firstDay()).toMatchObject({ reached: "visit", tags: { utm_content: "two_sides_in_ad" } });
    // In no test of how card 1 looks. The one of what follows a surprise has a row apart too.
    expect(testsDrawn()).toEqual([`${SURPRISE_SEND_TEST}:two_sides_in_ad`]);

    await tap("next-button");
    await tap("tap-0");
    expect(steps()).toEqual(["landing:two_sides_in_ad", "card_2:two_sides_in_ad"]);
    expect(firstDay().reached).toBe("card_1");
  });

  it("can offer to send the card when the side tapped was a surprise", async () => {
    jest.spyOn(Math, "random").mockReturnValue(0.99);
    await open(`/guess?${AD}&${MARS}`);
    expect(find("picked-in-ad")).not.toBeNull();
    expect(find("send-row-button")?.textContent).toBe("Ask a friend");
    expect(find("reveal-verdict-miss")?.textContent).toBe("Not this time.");
    await tap("next-button");
    expect(find("card")?.textContent).toContain(pack.cards[1].prompt);
  });

  it("stays on that row after a reload, and doesn't answer again", async () => {
    await open(`/guess?${AD}&${BEARS}`);
    await tap("next-button");
    await open(`/guess?${AD}&${MARS}`);
    expect(find("card")?.textContent).toContain(pack.cards[1].prompt);
    expect(loadGame(pack)?.here[0]?.guesses[0]).toBe(0);
    await tap("tap-0");
    expect(steps().slice(1)).toEqual(["landing:two_sides_in_ad", "card_2:two_sides_in_ad"]);
  });

  it("still knows it in a new tab, where the first answer given on the page is card 2's", async () => {
    await open(`/guess?${AD}&${BEARS}`);
    window.sessionStorage.clear();
    await open(`/guess?${AD}&${BEARS}`);
    expect(find("picked-in-ad")).not.toBeNull();
    expect(firstDay().reached).toBe("visit");
    expect(await gameSteps()).not.toContain("first_card_answered");

    await tap("next-button");
    await tap("tap-0");
    expect(steps().slice(1)).toEqual(["landing:two_sides_in_ad", "card_2:two_sides_in_ad"]);
    expect(firstDay().reached).toBe("card_1");
    expect(await gameSteps()).toContain("first_card_answered");
  });

  it("stays on that row after a reload when the browser has no room left", async () => {
    const makeRoom = fillLocalStorage();
    await open(`/guess?${AD}&${BEARS}`);
    await tap("next-button");
    await open(`/guess?${AD}&${BEARS}`);
    expect(find("card")?.textContent).toContain(pack.cards[1].prompt);
    await tap("tap-0");
    expect(steps().slice(1)).toEqual(["landing:two_sides_in_ad", "card_2:two_sides_in_ad"]);

    // There is room again. The game's next save is one that every tab reads, and so is the row.
    makeRoom();
    await tap("next-button");
    window.sessionStorage.clear();
    await open(`/guess?${AD}&${BEARS}`);
    expect(find("card")?.textContent).toContain(pack.cards[2].prompt);
    expect(steps().slice(3)).toEqual(["landing:two_sides_in_ad"]);
  });

  it("says what is next beside the pick on a short phone, where the page's own line is off the screen", async () => {
    await open(`/guess?${AD}&${MARS}`);
    const short = "[@media(max-width:767px)_and_(max-height:700px)]";
    expect(find("picked-in-ad-next")?.textContent?.trim()).toBe(`${pack.perRound - 1} more guesses, then your score.`);
    expect(find("picked-in-ad-next")?.className).toBe(`hidden ${short}:inline`);
    // The question and its explanation go under the button there, once.
    expect(find("prompt")?.parentElement?.parentElement?.className).toBe(`${short}:hidden`);
    expect(find("question-after-result")?.textContent).toContain(LEAD.prompt);
    expect(find("next-button-sticky")?.compareDocumentPosition(find("question-after-result") as Node)).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
  });

  it.each([
    ["without a pick", ""],
    ["with a pick for another question", `&${TESLA}`],
    ["with a pick for this question", `&${MARS}`],
  ])("keeps the game but not the credit for another ad's link %s", async (_, query) => {
    await open(`/guess?${AD}&${BEARS}`);
    await tap("next-button");
    await open(`/guess?${AD.replace("two_sides", "other_ad")}${query}`);
    expect(find("card")?.textContent).toContain(pack.cards[1].prompt);
    expect(loadGame(pack)?.here[0]?.guesses[0]).toBe(0);
    await tap("tap-0");
    expect(steps().slice(1)).toEqual(["landing:other_ad", "card_2:other_ad"]);

    // Back on the first ad, the visit is that ad's again.
    await open(`/guess?${AD}&${BEARS}`);
    expect(steps().slice(3)).toEqual(["landing:two_sides_in_ad"]);
  });

  it("knows the side by its name when the card lists the two the other way round", async () => {
    pack = packWith({ ...LEAD, options: [LEAD.options[1], LEAD.options[0]] } as VersusCard);
    await open(`/guess?${AD}&${BEARS}`);
    expect(find("picked-in-ad")?.textContent).toContain("Bears reach the Super Bowl");
    expect(find("reveal-verdict-miss")?.textContent).toBe("You got it.");
    expect(loadGame(pack)?.here[0]?.guesses[0]).toBe(1);
  });

  it.each([
    ["is about another question", TESLA],
    ["names only one side", "pick=mars-before-the-train"],
    ["names one side right and the other wrong", "pick=mars-before-the-train&over=celtics-win-the-east"],
  ])("asks card 1 as usual when the link %s", async (_, query) => {
    await open(`/guess?${AD}&${query}`);
    expect(find("reveal")).toBeNull();
    expect(find("card")?.textContent).toContain(LEAD.options[0].label);
    await tap("tap-0");
    expect(steps()).toEqual(["landing:two_sides", "card_1_tap:two_sides", "card_1:two_sides"]);
    // They met another card than the one they tapped, so they are in no test of card 1.
    expect(testsDrawn()).toEqual([`${SURPRISE_SEND_TEST}:two_sides`]);
  });

  it("changes nothing for a link that is no ad's", async () => {
    await open(`/guess?from=start&${MARS}`);
    expect(find("reveal")).toBeNull();
    expect(find("picked-in-ad")).toBeNull();
  });
});

describe("#15273: tapping a side of an ad that asks its own question", () => {
  it("opens on that question's result, then plays the day's cards from card 1", async () => {
    await open(`/guess?${AD}&opener=celtics&${TESLA}`);
    expect(find("ad-opener")).toBeNull();
    expect(find("ad-opener-answered")?.textContent).toContain("In the ad you picked “Tesla delivers a Roadster”.");
    expect(find("ad-opener-verdict")?.textContent).toContain("Good guess!");
    expect(find("picked-in-ad-next")?.textContent).toContain(`${pack.perRound} guesses, then your score.`);
    expect(find("ad-opener-warm-up")?.className).toContain(":hidden");
    expect(find("ad-visitor-identity")?.textContent).toContain(`${pack.perRound} quick guesses, then your score`);
    expect(steps()).toEqual(["landing:two_sides_in_ad"]);
    expect(testsDrawn().sort()).toEqual([
      `${SURPRISE_SEND_TEST}:two_sides_in_ad`,
      `${OPENER_SEND_TEST}:two_sides_in_ad`,
    ]);

    await tap("ad-opener-play");
    expect(find("reveal")).toBeNull();
    expect(find("card")?.textContent).toContain(LEAD.options[0].label);
    await tap("tap-0");
    expect(steps()).toEqual([
      "landing:two_sides_in_ad",
      "card_1_tap:two_sides_in_ad",
      "card_1:two_sides_in_ad",
    ]);
  });

  it("keeps the row for a new tab once a full browser has room again", async () => {
    const makeRoom = fillLocalStorage();
    await open(`/guess?${AD}&opener=celtics&${TESLA}`);
    await tap("ad-opener-play");
    makeRoom();
    await tap("tap-0");
    await tap("next-button");
    window.sessionStorage.clear();
    await open(`/guess?${AD}&opener=celtics&${TESLA}`);
    expect(find("card")?.textContent).toContain(pack.cards[1].prompt);
    await tap("tap-0");
    expect(steps().slice(-2)).toEqual(["landing:two_sides_in_ad", "card_2:two_sides_in_ad"]);
  });

  it("answers card 1 with the side tapped on a day when that question is card 1", async () => {
    opener = async () => reply(200, { name: "celtics", card: { ...LEAD, id: "ad_bearsmars" } });
    await open(`/guess?${AD}&opener=bearsmars&${MARS}`);
    expect(find("ad-opener-answered")).toBeNull();
    expect(find("picked-in-ad")?.textContent).toContain("Mars before the train");
    expect(steps()).toEqual(["landing:two_sides_in_ad"]);
    await tap("next-button");
    expect(find("card")?.textContent).toContain(pack.cards[1].prompt);
  });

  it("asks that question as usual when the side isn't one of its two", async () => {
    await open(`/guess?${AD}&opener=celtics&${MARS}`);
    expect(find("ad-opener")).not.toBeNull();
    expect(steps()).toEqual(["landing:two_sides"]);
  });

  it("asks the day's card 1 when the server has no such question", async () => {
    opener = async () => reply(404);
    await open(`/guess?${AD}&opener=celtics&${TESLA}`);
    expect(find("card")?.textContent).toContain(LEAD.options[0].label);
    expect(steps()).toEqual(["landing:two_sides"]);
  });
});

describe("#15273: the names on an ad's links", () => {
  it("makes a name from a side's short words", () => {
    expect(sideName("U.S. confirms aliens")).toBe("u-s-confirms-aliens");
    expect(sideName("Costco’s hot dog")).toBe("costcos-hot-dog");
  });

  it("adds the ending within the longest tag the counters take", () => {
    const tag = (search: string) => new URLSearchParams(inAdSearch(search)).get("utm_content");
    expect(tag("?utm_content=two_sides&pick=x")).toBe("two_sides_in_ad");
    expect(tag(`?utm_content=${"a".repeat(40)}`)).toBe(`${"a".repeat(34)}_in_ad`);
    expect(tag("?utm_source=meta")).toBe("in_ad");
  });

  it("tells the two sides of every hand-picked question apart", () => {
    const leads = JSON.parse(
      readFileSync(path.join(__dirname, "../../../backend/data/guess/daily_lead_questions.json"), "utf8"),
    );
    const openers = JSON.parse(readFileSync(path.join(__dirname, "../../../backend/data/guess/ad_openers.json"), "utf8"));
    const questions = [...Object.values(leads.days), ...Object.values(openers.openers)] as VersusCard[];
    expect(questions.length).toBeGreaterThan(0);
    for (const card of questions) {
      const [first, second] = card.options.map((option) => sideName(option.short));
      expect(adPickFor(new URLSearchParams({ pick: first, over: second }), card)).toBe(0);
      expect(adPickFor(new URLSearchParams({ pick: second, over: first }), card)).toBe(1);
    }
  });
});
