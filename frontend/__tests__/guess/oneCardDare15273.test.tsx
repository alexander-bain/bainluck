/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));
jest.mock("@/lib/guess/analytics", () => ({
  ...jest.requireActual("@/lib/guess/analytics"),
  trackGuessLinkShare: jest.fn(),
}));
jest.mock("@/lib/guess/dailyFunnelAttribution", () => {
  const actual = jest.requireActual("@/lib/guess/dailyFunnelAttribution");
  return { ...actual, recordDailyFunnelStep: jest.fn(actual.recordDailyFunnelStep) };
});

import GuessPageClient from "@/app/guess/GuessPageClient";
import { GAME_STICKY_CTA_CLASS } from "@/app/guess/playStyles";
import { trackGuessLinkShare } from "@/lib/guess/analytics";
import { recordDailyFunnelStep, resetDailyFunnelAttributionForTests } from "@/lib/guess/dailyFunnelAttribution";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { saveFriendAnswer } from "@/lib/guess/friendAnswers";
import { friendQuestionFrom } from "@/lib/guess/oneQuestion";
import { GUESS_PACKS } from "@/lib/guess/packs";
import { saveBetCheckAnswer, saveGame, type SavedGame } from "@/lib/guess/storage";
import { bestDare, dareMoment } from "@/lib/guess/surprise";
import type { ChanceCard, CountCard, FourCard, GamePack, PackCard, SideCard, VersusCard } from "@/lib/guess/types";
import { resetVersionsForTests } from "@/lib/guess/versions";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2024-07-15";
const DARE = "Stump a friend on this one";
const base = (n: number) => ({
  id: `synthetic-${n}`,
  ours: false,
  topic: "Made up",
  emoji: "🪁",
  prompt: `Synthetic card ${n}`,
  short: `Short ${n}`,
  context: `Context ${n}`,
});
const option = (name: string, percent: number) => ({ label: `The ${name}`, short: name, emoji: "🪁", percent });
const side = (n: number, answer: number): SideCard => ({ ...base(n), kind: "side", flavor: "side", extras: [], answer });
const versus = (n: number, a: number, b: number): VersusCard => ({
  ...base(n),
  kind: "versus",
  flavor: "versus",
  options: [option("kite record", a), option("lantern parade", b)],
});
const four = (n: number, answer: number, options: number[]): FourCard => ({ ...base(n), kind: "four", flavor: "four", extras: [], answer, options });
const chance = (n: number, answer: number): ChanceCard => ({ ...base(n), kind: "chance", flavor: "straight", extras: [], answer });
const count: CountCard = { ...base(13), kind: "count", flavor: "count", answer: 4, max: 9, step: 3, noun: "teams" };

// Wrong by 53, 34, 14, 6 and 17 on the first five. Card 6 is a bold one to get right.
const CARDS: PackCard[] = [
  versus(1, 71, 18), side(2, 84), side(3, 36), versus(4, 30, 24), side(5, 67),
  four(6, 8, [8, 27, 55, 83]), four(7, 34, [12, 34, 58, 79]), four(8, 55, [5, 20, 55, 70]), four(9, 30, [30, 50, 65, 80]), four(10, 90, [3, 21, 47, 90]),
  chance(11, 12), chance(12, 63), count, chance(14, 88), chance(15, 39),
];
const RIGHT = CARDS.map(fullGuess);
const PACK: GamePack = {
  id: DAY,
  code: "p15273dare",
  asOf: "Mon Jul 15, 9:00 AM PT",
  perRound: 5,
  steps: ["Easy", "Medium", "Hard"].map((name) => ({ name, how: "Tap." })),
  coinTaps: CARDS.map((_, i) => (i < 10 ? 0 : null)),
  topics: [],
  cards: CARDS,
};
const TAGS = "utm_source=share&utm_medium=web&utm_campaign=game";
const ORDINARY = "/guess?from=start";
const AD = "/guess?utm_source=meta&utm_medium=paid_social&utm_campaign=made_up&utm_content=ad_a";
const fromFriend = (pick: number) => `/guess?c=invite&day=${DAY}&ask=${pick}&utm_content=dare&${TAGS}`;

describe("#15273: which answers are worth daring a friend with", () => {
  it.each([
    ["a tap missed by a lot", CARDS[0], 1, "shock"],
    ["a tap missed by 14", CARDS[2], 1, null],
    ["a tap missed by 24", versus(1, 50, 26), 1, null],
    ["a tap missed by 25", versus(1, 50, 25), 1, "shock"],
    ["a plain tap that was right", CARDS[1], 1, null],
    ["a long shot picked out of four", CARDS[5], 0, "nailed"],
    ["a near certainty picked out of four", CARDS[9], 3, "nailed"],
    ["an ordinary one of four", CARDS[6], 1, null],
    ["24 of four, right", four(6, 24, [24, 40, 55, 83]), 0, "nailed"],
    ["25 of four, right", four(6, 25, [25, 40, 55, 83]), 0, null],
    ["75 of four, right", four(6, 75, [25, 40, 55, 75]), 3, null],
    ["76 of four, right", four(6, 76, [25, 40, 55, 76]), 3, "nailed"],
    ["the wrong one of four by 47", CARDS[5], 2, "shock"],
    ["a slider off by 25", CARDS[10], 37, "shock"],
    ["a slider off by 24", CARDS[10], 36, null],
    ["a bold slider within 8", CARDS[10], 20, "nailed"],
    ["a bold slider off by 9", CARDS[10], 21, null],
    ["a careful slider that was close", CARDS[11], 60, null],
    ["a card a link can't carry", CARDS[12], 9, null],
    ["no answer", CARDS[0], null, null],
    ["an answer that isn't on the card", CARDS[0], 4, null],
  ] as [string, PackCard, number | null, string | null][])("%s", (_what, card, pick, moment) => {
    expect(dareMoment(card, pick)).toBe(moment);
  });

  it("finds the one card of the first five", () => {
    // The biggest miss, wherever it is.
    expect(bestDare(PACK, [0, 0, 1, 0, 0], 5)).toEqual({ index: 1, pick: 0 });
    expect(bestDare(PACK, [1, 0, 1, 0, 1], 5)).toEqual({ index: 0, pick: 1 });
    // A close call is nothing to send, and neither is a later card.
    expect(bestDare(PACK, [0, 1, 0, 1, 1], 5)).toBeNull();
    expect(bestDare(PACK, [0, 1, 0, 0, 1, 2], 5)).toBeNull();
    // With nothing missed, the first bold call that came off.
    const bold = { ...PACK, cards: [CARDS[1], CARDS[5], CARDS[9], CARDS[0], CARDS[4]] };
    expect(bestDare(bold, [1, 0, 3, 0, 1], 5)).toEqual({ index: 1, pick: 0 });
    expect(bestDare(bold, [1, 0, 3, 0, 0], 5)).toEqual({ index: 4, pick: 0 });
  });
});

describe("#15273: daring a friend with one card", () => {
  const realFetch = globalThis.fetch;
  const realScrollTo = window.scrollTo;
  const realShare = (navigator as { share?: unknown }).share;
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot> | null = null;
  let share: jest.Mock;
  let served: GamePack;
  let today: string;
  const find = (testId: string) => host.querySelector<HTMLElement>(`[data-testid="${testId}"]`);
  const sends = () =>
    Array.from(host.querySelectorAll('[data-testid="send-row-button"], [data-testid="ask-a-friend-send"]'), (el) => el.textContent);
  const called = (part: string) =>
    jest.mocked(globalThis.fetch).mock.calls.filter(([input]) => String(input).includes(part)).map(([, init]) => JSON.parse(String(init?.body)));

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

  async function answer(pick: number): Promise<void> {
    const slider = host.querySelector<HTMLInputElement>('input[type="range"]');
    if (slider) {
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(slider, String(pick));
        slider.dispatchEvent(new Event("input", { bubbles: true }));
      });
    } else {
      await click(`tap-${pick}`);
    }
    if (find("lock-button")) await click("lock-button");
    expect(find("reveal")).not.toBeNull();
  }

  async function play(picks: number[]): Promise<void> {
    for (const pick of picks) {
      await answer(pick);
      await click("next-button");
      if (find("round-button")) await click("round-button");
    }
  }

  const resume = async (game: Partial<SavedGame> & Pick<SavedGame, "index" | "here">, address = "/guess") => {
    saveGame({ packId: DAY, phase: "reveal", turn: 0, link: [], ...game });
    await open(address);
    if (find("carry-on")) await click("carry-on");
    await settle(() => find("reveal") !== null);
  };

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
    jest.mocked(trackGuessLinkShare).mockClear();
    jest.mocked(recordDailyFunnelStep).mockClear();
    served = PACK;
    today = DAY;
    share = jest.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "share", { configurable: true, value: share });
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const body = String(input).includes("/api/guess/today")
        ? { day: DAY, today_day: today, is_today: today === DAY, edition_code: PACK.code, pack: served }
        : { entries: [] };
      return { ok: true, status: 200, json: async () => body } as unknown as Response;
    }) as typeof fetch;
    host = document.body.appendChild(document.createElement("div"));
  });

  afterEach(async () => {
    if (root) await act(async () => root?.unmount());
    root = null;
    host.remove();
    jest.restoreAllMocks();
    globalThis.fetch = realFetch;
    window.scrollTo = realScrollTo;
    Object.defineProperty(navigator, "share", { configurable: true, value: realShare });
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.replaceState(null, "", "/");
    jest.useRealTimers();
  });

  it("offers a shock on card 1, in the row with the next card, and nothing else to send", async () => {
    await open(ORDINARY);
    await answer(1);
    expect(sends()).toEqual([DARE]);
    expect(find("next-button-sticky")?.contains(find("send-row-button"))).toBe(true);
    expect(find("next-button-sticky")?.contains(find("next-button"))).toBe(true);
    // The row under it needs the room: the cross, the +0 and the button say what a note would.
    expect(find("reveal-verdict")?.textContent).toContain("+0");
    expect(find("tap-note")).toBeNull();
    expect(find("reveal")?.textContent).toContain("The world says");
    expect(find("reveal")?.className).toMatch(/space-y-2 .*:order-first/);
    expect(find("context")?.textContent).toBe("Context 1");

    // The second half of a double tap on the answer sends nothing.
    await act(async () => find("send-row-button")?.click());
    expect(share).not.toHaveBeenCalled();
  });

  it("sends that card, a link with the player's own pick and a board for the two, and counts it once in each place", async () => {
    await open(ORDINARY);
    await answer(1);
    await click("send-row-button");
    await settle(() => called("/api/guess/funnel/event").some((event) => event.step === "question_share"));
    const { text, url } = share.mock.calls[0][0] as { text: string; url: string };
    expect(text).toBe("Synthetic card 1? kite record, or lantern parade. I made my call. What's yours?");
    const params = new URL(url).searchParams;
    expect(friendQuestionFrom(params, PACK)).toEqual({ index: 0, pick: 1 });
    expect(params.get("utm_content")).toBe("one_question");
    expect(params.get("rival")).toMatch(/^[a-z0-9]{10}$/);
    expect(params.has("group")).toBe(false);
    // Never a step of a test some ad visitors are in.
    expect(jest.mocked(recordDailyFunnelStep).mock.calls.filter(([step]) => step === "question_share")).toEqual([
      ["question_share", { roundKey: DAY, versionStep: null }],
    ]);
    expect(trackGuessLinkShare).toHaveBeenCalledTimes(1);
    expect(trackGuessLinkShare).toHaveBeenCalledWith(
      expect.objectContaining({ guess_day: DAY, share_surface: "one_question", share_method: "native_share", has_group: false }),
    );
    // No server row for a dare: the only thing it posts is its own count.
    const posts = jest.mocked(globalThis.fetch).mock.calls.filter(([, init]) => init?.method === "POST").map(([input]) => String(input));
    for (const post of posts) expect(post).toMatch(/funnel/);
  });

  const NOTE = "Once you finish, they can see your name and score. You'll see theirs if they keep score.";
  /** Presses the one send on the screen, and says whether its link held a board's code. */
  const sentABoard = async () => {
    await click(find("send-row-button") ? "send-row-button" : "ask-a-friend-send");
    return new URL((share.mock.calls.at(-1)![0] as { url: string }).url).searchParams.has("rival");
  };

  it.each([
    ["a dare on card 1", ORDINARY, [1], true],
    ["a dare on a slider", ORDINARY, [...RIGHT.slice(0, 10), 60], true],
    ["the milder ask on card 1", ORDINARY, [0], true],
    ["the question they were sent, passed on", fromFriend(0), [1], false],
    ["a dare from somebody on a friend's board", `${fromFriend(0)}&rival=friend1234`, [1, 0], false],
    ["an earlier day's dare", `/guess?day=${DAY}`, [1], false],
  ] as [string, string, number[], boolean][])("says that scores will be seen if and only if the link has a board: %s", async (what, address, picks, boarded) => {
    if (what.startsWith("an earlier day")) today = "2024-07-16";
    await open(address);
    if (!find("card")) await click("start-button");
    await play(picks.slice(0, -1));
    await answer(picks[picks.length - 1]);
    expect(sends()).toHaveLength(1);
    // Before the tap, and in the page's flow under the row, where it can't push the row down.
    const note = find("shares-board-note");
    expect(note?.textContent ?? null).toBe(boarded ? NOTE : null);
    if (note) expect(find(find("send-row-button") ? "next-button-sticky" : "ask-a-friend-send")!.nextElementSibling).toBe(note);
    expect(await sentABoard()).toBe(boarded);
  });

  /** What a tap on the one send on this screen says. */
  const sentWords = async (offer: string) => {
    expect(sends()).toEqual([offer]);
    await click(find("send-row-button") ? "send-row-button" : "ask-a-friend-send");
    return (share.mock.calls.at(-1)![0] as { text: string }).text;
  };
  const startOver = async () => {
    await act(async () => root?.unmount());
    root = null;
    window.localStorage.clear();
    window.sessionStorage.clear();
    saveBetCheckAnswer("no");
  };

  it("says the same about card 1 whether they got it right or wrong", async () => {
    await open(ORDINARY);
    await answer(1);
    const missed = await sentWords(DARE);
    expect(missed).toBe("Synthetic card 1? kite record, or lantern parade. I made my call. What's yours?");
    await startOver();
    await open(ORDINARY);
    await answer(0);
    expect(await sentWords("Ask a friend this one")).toBe(missed);
  });

  it.each([
    ["right", 0, "Ask a friend this one"],
    ["wrong by 16", 1, "Ask a friend"],
  ])("says the same about card 1 after a friend's other card: %s", async (_what, pick, offer) => {
    served = { ...PACK, cards: [versus(1, 60, 44), ...CARDS.slice(1)] };
    await open(`${fromFriend(1)}&card=5`);
    await click("tap-1");
    await click("friend-card-play");
    await answer(pick);
    expect(await sentWords(offer)).toBe("Synthetic card 1? kite record, or lantern parade. I made my call. What's yours?");
  });

  /** The link the one send on this screen gives, without the two values that are this player's own. */
  const sentLinkShape = async () => {
    await click(find("send-row-button") ? "send-row-button" : "ask-a-friend-send");
    const link = new URL((share.mock.calls.at(-1)![0] as { url: string }).url);
    for (const own of ["ask", "rival"]) if (link.searchParams.has(own)) link.searchParams.set(own, "x");
    return link.href;
  };

  // Card 1 can be sent after any answer. A tag or a board on only some of its links would say which it was.
  it.each([
    ["the day's game", ORDINARY, DAY, [1, 0]],
    ["a game that began with a friend's card", `${fromFriend(1)}&card=5`, DAY, [1, 0]],
    ["an earlier day's game", `/guess?day=${DAY}`, "2024-07-16", [1, 0]],
  ] as [string, string, string, number[]][])("gives card 1 the same link after a right and a wrong answer: %s", async (_what, address, now, picks) => {
    const shapes: string[] = [];
    // Right, wrong by a lot, and wrong by 16.
    for (const [card, pick] of [[CARDS[0], picks[0]], [CARDS[0], picks[1]], [versus(1, 60, 44), 1]] as [PackCard, number][]) {
      if (root) await startOver();
      today = now;
      served = { ...PACK, cards: [card, ...CARDS.slice(1)] };
      await open(address);
      if (find("friend-card")) {
        await click("tap-1");
        await click("friend-card-play");
      } else if (!find("card")) await click("start-button");
      await answer(pick);
      shapes.push(await sentLinkShape());
    }
    expect(new Set(shapes).size).toBe(1);
    expect(shapes[0]).toContain("utm_content=one_question&");
    expect(shapes[0].includes("rival=x")).toBe(now === DAY);
  });

  // That button is there only after a miss, so a pick in the message would name the wrong answer of two.
  it("doesn't say what they picked on a later card of a game that began with a friend's card", async () => {
    await open(fromFriend(1));
    await answer(0);
    await click("next-button");
    await play([1]);
    await answer(1);
    expect(find("prompt")?.textContent).toBe("Synthetic card 3");
    expect(await sentWords("Ask a friend")).toBe("Synthetic card 3: above or below a 50% chance? I made my call. What's yours?");
  });

  it("keeps a dare's row readable with large text, and nothing shows through it", async () => {
    await open(ORDINARY);
    await answer(1);
    expect(find("next-button-sticky")?.className).toContain("flex-wrap");
    expect(find("next-button-sticky")?.className).toContain("bg-surface-card");
    // The next card's button is as wide as its words at least, so it takes a line of its own when it must.
    expect(find("next-button")!.closest("[class*='flex-[999_1_0%]']")?.className).not.toContain("min-w-0");
  });

  it.each([
    ["a dare", ORDINARY, [1, 3], "py-1"],
    ["an ordinary answer", ORDINARY, [1, 0], "py-2"],
    ["an ad visitor's", AD, [1, 3], "py-2"],
  ])("draws four names in low rows only where a dare's buttons go under them: %s", async (_what, address, picks, padding) => {
    const leader = {
      ...base(2), kind: "leader", flavor: "leader", independent: false,
      options: [option("otters", 41), option("herons", 22), option("foxes", 14), option("maples", 9)],
    } as PackCard;
    served = { ...PACK, cards: [CARDS[0], leader, ...CARDS.slice(2)] };
    await open(address);
    await play(picks.slice(0, 1));
    await answer(picks[1]);
    const rows = Array.from(find("choices")!.children);
    expect(rows).toHaveLength(4);
    for (const row of rows) expect(row.className.split(" ")).toContain(padding);
  });

  it("keeps the same board on a second dare the same day", async () => {
    await open(ORDINARY);
    await answer(1);
    await click("send-row-button");
    await click("next-button");
    await answer(0);
    expect(sends()).toEqual([DARE]);
    await click("send-row-button");
    const [first, second] = share.mock.calls.map(([sent]) => new URL((sent as { url: string }).url).searchParams);
    expect(second.get("card")).toBe("2");
    expect(second.get("rival")).toBe(first.get("rival"));
  });

  it.each([
    ["a milder miss on card 1 keeps the plain ask", [0], ["Ask a friend this one"]],
    ["a miss by 14 on card 3 offers nothing", [0, 1, 1], []],
    ["a bold call on card 6 is offered", [0, 1, 0, 0, 1, 0], [DARE]],
    ["an ordinary right answer on card 7 is not", [0, 1, 0, 0, 1, 0, 1], []],
    ["a slider off by a lot on card 11 is offered", [...RIGHT.slice(0, 10), 60], [DARE]],
    ["a card a link can't carry is not, on card 13", [...RIGHT.slice(0, 12), 9], []],
  ] as [string, number[], string[]][])("%s", async (_what, picks, expected) => {
    await open(ORDINARY);
    await play(picks.slice(0, -1));
    await answer(picks[picks.length - 1]);
    expect(sends()).toEqual(expected);
  });

  it("keeps the note and the heading on an answer with no dare", async () => {
    await open(ORDINARY);
    await play([0, 1]);
    await answer(1);
    expect(sends()).toEqual([]);
    expect(find("tap-note")?.textContent).toMatch(/^[^?]+\.$/);
    expect(find("reveal")?.textContent).toContain("The world says");
    expect(find("reveal")?.className).toContain("space-y-3");
    expect(find("reveal")?.className).not.toContain("order-first");
  });

  const shocked = (name: string) => ({ ...emptyEntry(PACK, name, "here"), guesses: CARDS.map((_, i) => (i === 0 ? 1 : null)) });

  it("is not offered in a group, or with two playing on one phone", async () => {
    await resume({ index: 0, here: [shocked("You")], groupCode: "group12345", joinedGroups: ["group12345"] }, "/guess?group=group12345");
    expect(sends()).not.toContain(DARE);
    await act(async () => root?.unmount());
    window.localStorage.clear();
    saveBetCheckAnswer("no");
    await resume({ index: 0, here: [shocked("Jordan"), shocked("Taylor")] });
    expect(sends()).not.toContain(DARE);
  });

  it.each([0, 0.9])("changes nothing for somebody from an ad (draw %s)", async (draw) => {
    jest.spyOn(Math, "random").mockReturnValue(draw);
    await open(AD);
    jest.setSystemTime(Date.now() + 1000);
    await answer(1);
    expect(sends()).not.toContain(DARE);
    for (const send of sends()) expect(send).toBe("Ask a friend");
    expect(find("shares-board-note")).toBeNull();
    if (find("send-row-button")) {
      expect(find("next-button-sticky")?.className).toBe(`${GAME_STICKY_CTA_CLASS} flex gap-2`);
      expect(find("next-button-sticky")?.firstElementChild?.className).toMatch(/^flex w-\[38%\] shrink-0/);
    }
    expect(host.textContent).not.toContain(DARE);
    expect(find("reveal")?.textContent).toContain("The world says");
    expect(find("reveal")?.className).toContain("space-y-3");
    expect(Object.keys(window.localStorage).filter((key) => key.includes("rival"))).toEqual([]);
  });

  it("changes nothing on card 1 from a friend's link in a game that began at an ad", async () => {
    saveGame({ packId: DAY, phase: "play", index: 0, turn: 0, here: [emptyEntry(PACK, "You", "here")], link: [], betCheckBeforeCardTwo: true });
    await open(`${fromFriend(0)}&rival=friend1234`);
    if (find("carry-on")) await click("carry-on");
    await answer(1);
    expect(find("friend-compare")?.textContent).toMatch(/Your friend/);
    expect(find("friend-pass-on")).not.toBeNull();
    expect(find("friend-strip")).toBeNull();
    expect(find("keep-score-note")).toBeNull();
    expect(find("next-button")?.textContent).not.toContain("Keep score");
    expect(find("context")?.textContent).toBe("Context 1");
    expect(find("reveal")?.textContent).toContain("The world says");
    expect(find("reveal")?.className).toContain("space-y-3");
  });

  it("is not offered on a built-in set", async () => {
    const legacy = GUESS_PACKS[0];
    const index = legacy.cards.findIndex((card) => [0, 1].some((pick) => dareMoment(card, pick) === "shock"));
    const pick = [0, 1].find((one) => dareMoment(legacy.cards[index], one) === "shock")!;
    const here = [{ ...emptyEntry(legacy, "You", "here"), guesses: legacy.cards.map((card, i) => (i < index ? fullGuess(card) : i === index ? pick : null)) }];
    saveGame({ packId: legacy.id, phase: "reveal", index, turn: 0, here, link: [] });
    await open(`/guess#g=${legacy.code}`);
    if (find("carry-on")) await click("carry-on");
    await settle(() => find("reveal") !== null);
    expect(find("reveal-verdict")?.textContent).toContain("+0");
    expect(sends()).toEqual([]);
    expect(Object.keys(window.localStorage).filter((key) => key.includes("rival"))).toEqual([]);
  });

  it("is not offered on a card kept from a friend's link", async () => {
    saveFriendAnswer(PACK, { index: 1, pick: 0 });
    await open(ORDINARY);
    await play([0]);
    await settle(() => find("reveal") !== null);
    expect(find("kept-answer-note")).not.toBeNull();
    expect(find("reveal-verdict")?.textContent).toContain("+0");
    expect(sends()).toEqual([]);
  });

  it("puts no board on a dare from an earlier day's cards", async () => {
    today = "2024-07-16";
    await open(`/guess?day=${DAY}`);
    if (!find("card")) await click("start-button");
    await answer(1);
    expect(sends()).toEqual([DARE]);
    await click("send-row-button");
    const params = new URL((share.mock.calls[0][0] as { url: string }).url).searchParams;
    expect(params.get("day")).toBe(DAY);
    expect(params.has("rival")).toBe(false);
    expect(Object.keys(window.localStorage).filter((key) => key.includes("rival"))).toEqual([]);
  });

  it("gives a friend the dare on a shock, the milder ask on a smaller surprise, and neither on the card they were sent", async () => {
    await open(fromFriend(0));
    await answer(1);
    expect(sends()).toEqual(["Ask another friend"]);
    await click("next-button");
    await answer(0);
    expect(sends()).toEqual([DARE]);
    await click("next-button");
    await answer(1);
    expect(sends()).toEqual(["Ask a friend"]);
  });

  describe("after the first five", () => {
    const five = async (address: string, picks: number[]) => {
      await open(address);
      for (const pick of picks) {
        await answer(pick);
        await click("next-button");
      }
      expect(find("step-end")).not.toBeNull();
    };

    it("offers the hardest card, and sends that one", async () => {
      await five(ORDINARY, [0, 0, 1, 0, 1]);
      expect(find("dare-five")?.querySelector("h3")?.textContent).toBe("Your hardest card so far");
      expect(find("dare-five")?.textContent).toContain("Synthetic card 2");
      expect(sends()).toEqual([DARE]);
      await click("ask-a-friend-send");
      const params = new URL((share.mock.calls[0][0] as { url: string }).url).searchParams;
      expect(friendQuestionFrom(params, PACK)).toEqual({ index: 1, pick: 0 });
      expect(params.get("utm_content")).toBe("dare_five");
      expect(params.get("rival")).toMatch(/^[a-z0-9]{10}$/);
      expect(find("dare-five")?.contains(find("shares-board-note"))).toBe(true);
      expect(find("ask-a-friend-send")?.nextElementSibling).toBe(find("shares-board-note"));
      expect(find("shares-board-note")?.textContent).toBe(NOTE);
      // The way on is still the first thing on the screen.
      const way = find("round-button");
      expect(way!.compareDocumentPosition(find("dare-five")!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    });

    it("offers the bold call that came off when nothing was missed", async () => {
      served = { ...PACK, cards: [CARDS[1], CARDS[5], CARDS[2], CARDS[0], CARDS[4], ...CARDS.slice(5)] };
      await five(ORDINARY, [1, 0, 0, 0, 1]);
      expect(find("dare-five")?.querySelector("h3")?.textContent).toBe("Your best call so far");
      expect(find("dare-five")?.textContent).toContain("Synthetic card 6");
      expect(sends()).toEqual([DARE]);
    });

    it("offers nothing when none of them is worth sending", async () => {
      await five(ORDINARY, [0, 1, 0, 1, 1]);
      expect(find("dare-five")).toBeNull();
      expect(sends()).toEqual([]);
    });

    it("gives a friend their score to send back, and no second thing", async () => {
      await five(fromFriend(0), [1, 0, 1, 1, 0]);
      expect(find("dare-five")).toBeNull();
      expect(sends()).toEqual(["Send your score back"]);
    });

    it("isn't there after ten cards", async () => {
      await open(ORDINARY);
      await play([0, 0, 1, 0, 0]);
      for (const pick of [3, 3, 0, 3, 0]) {
        await answer(pick);
        await click("next-button");
      }
      expect(find("step-end")?.getAttribute("data-step")).toBe("2");
      expect(sends()).toEqual([]);
    });

    const missed = (name: string) => ({
      ...emptyEntry(PACK, name, "here"),
      guesses: CARDS.map((_, i) => ([1, 0, 1, 1, 0][i] ?? null)),
    });

    it.each([
      ["two playing on one phone", "/guess", { here: [missed("Jordan"), missed("Taylor")] }, null],
      ["a group", "/guess?group=group12345", { here: [missed("You")], groupCode: "group12345", joinedGroups: ["group12345"] }, null],
      ["a game that began at an ad", "/guess", { here: [missed("You")], betCheckBeforeCardTwo: true }, null],
      ["the same answers from one person", "/guess", { here: [missed("You")] }, DARE],
    ] as [string, string, Partial<SavedGame> & Pick<SavedGame, "here">, string | null][])("for %s", async (_what, address, game, send) => {
      // With a slider among them, the five end on this screen for somebody from an ad too.
      served = { ...PACK, cards: CARDS.map((card, i) => (i === 3 ? CARDS[10] : card)) };
      saveGame({ packId: DAY, phase: "round", index: 4, turn: 0, link: [], ...game });
      await open(address);
      if (find("carry-on")) await click("carry-on");
      await settle(() => find("step-end") !== null);
      expect(find("step-end")).not.toBeNull();
      expect(find("dare-five")?.querySelector("button")?.textContent ?? null).toBe(send);
    });

    it("isn't there for somebody from an ad", async () => {
      await open(AD);
      jest.setSystemTime(Date.now() + 1000);
      for (const pick of [1, 0, 1, 1, 0]) {
        await answer(pick);
        await click("next-button");
      }
      await settle(() => find("card") === null);
      expect(find("dare-five")).toBeNull();
      expect(host.textContent).not.toContain(DARE);
    });
  });
});
