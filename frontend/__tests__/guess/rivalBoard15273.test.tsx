/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import GuessPageClient from "@/app/guess/GuessPageClient";
import { dareSending } from "@/app/guess/OneQuestion";
import { GAME_STICKY_CTA_CLASS } from "@/app/guess/playStyles";
import { fetchGroupBoard, generateGroupCode, GROUP_CODE_RE, submitGroupEntry } from "@/lib/guess/api";
import { resetDailyFunnelAttributionForTests } from "@/lib/guess/dailyFunnelAttribution";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { winnerLine } from "@/lib/guess/oneQuestion";
import {
  freshGroupCode,
  joinedRivalBoard,
  joinRivalBoard,
  myRivalCode,
  noteBoardSaved,
  noteOpenGame,
  noteRivalSent,
  offeredRivalBoard,
  offerRivalBoard,
  rivalBoardForFinish,
} from "@/lib/guess/rivalBoard";
import { clearAllGuessDeviceData, loadGame, saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { ChanceCard, FourCard, GamePack, LeaderCard, PackCard, SideCard, VersusCard } from "@/lib/guess/types";
import { resetVersionsForTests } from "@/lib/guess/versions";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2024-07-15";
const NEXT_DAY = "2024-07-16";
const CODE = "friend1234";
const SLOT = `bainluck_guess_rival_v1:${DAY}`;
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
const four = (n: number): FourCard => ({ ...base(n), kind: "four", flavor: "four", extras: [], answer: 8, options: [8, 27, 55, 83] });
const chance = (n: number): ChanceCard => ({ ...base(n), kind: "chance", flavor: "straight", extras: [], answer: 12 });
const leader = (n: number): LeaderCard => ({
  ...base(n),
  kind: "leader",
  flavor: "leader",
  independent: false,
  options: [option("otters", 41), option("herons", 22), option("foxes", 14), option("maples", 9)],
});
const CARDS: PackCard[] = [
  versus(1, 71, 18), side(2, 84), versus(3, 71, 18), side(4, 36), side(5, 67),
  ...[6, 7, 8, 9, 10].map(four), ...[11, 12, 13, 14, 15].map(chance),
];
const RIGHT = CARDS.map(fullGuess);
const PACK: GamePack = {
  id: DAY,
  code: "p15273riv",
  asOf: "Mon Jul 15, 9:00 AM PT",
  perRound: 5,
  steps: ["Easy", "Medium", "Hard"].map((name) => ({ name, how: "Tap." })),
  coinTaps: CARDS.map((_, i) => (i < 10 ? 0 : null)),
  topics: [],
  cards: CARDS,
};
const TAGS = "utm_content=dare&utm_source=share&utm_medium=web&utm_campaign=game";
const link = (card: number, pick: number, rival: string | null = CODE, day = DAY) =>
  `/guess?c=invite&day=${day}&ask=${pick}${card > 1 ? `&card=${card}` : ""}${rival === null ? "" : `&rival=${rival}`}&${TAGS}`;

beforeEach(() => {
  window.localStorage.clear();
  noteOpenGame(null);
});

describe("#15273: the board two people can share from one card", () => {
  it("makes codes the server takes, and not the same one twice", () => {
    const codes = Array.from({ length: 200 }, freshGroupCode);
    for (const code of codes) expect(code).toMatch(/^[a-z0-9]{10}$/);
    for (const code of codes) expect(code).toMatch(GROUP_CODE_RE);
    expect(new Set(codes).size).toBe(200);
  });

  it("is the one on this browser's own dares from the first of them, sent or not", () => {
    expect(rivalBoardForFinish(DAY)).toBeNull();
    const mine = myRivalCode(DAY);
    expect(mine).toMatch(GROUP_CODE_RE);
    expect(myRivalCode(DAY)).toBe(mine);
    expect(rivalBoardForFinish(DAY)).toBe(mine);
    noteRivalSent(DAY);
    expect(rivalBoardForFinish(DAY)).toBe(mine);
  });

  it("is a friend's only once they said yes", () => {
    offerRivalBoard(DAY, CODE);
    expect(offeredRivalBoard(DAY)).toBe(CODE);
    expect(joinedRivalBoard(DAY)).toBeNull();
    expect(rivalBoardForFinish(DAY)).toBeNull();
    joinRivalBoard(DAY, CODE);
    expect(joinedRivalBoard(DAY)).toBe(CODE);
    expect(offeredRivalBoard(DAY)).toBeNull();
    expect(rivalBoardForFinish(DAY)).toBe(CODE);
  });

  it("can still be a friend's after a dare that nobody was sent", () => {
    myRivalCode(DAY);
    offerRivalBoard(DAY, CODE);
    expect(offeredRivalBoard(DAY)).toBe(CODE);
    joinRivalBoard(DAY, CODE);
    expect(rivalBoardForFinish(DAY)).toBe(CODE);
  });

  it("puts no friend's board on a dare, and swaps no board somebody was sent", () => {
    offerRivalBoard(DAY, CODE);
    joinRivalBoard(DAY, CODE);
    expect(myRivalCode(DAY)).toBeNull();
    offerRivalBoard(DAY, "someone999");
    expect(offeredRivalBoard(DAY)).toBeNull();
    expect(rivalBoardForFinish(DAY)).toBe(CODE);

    window.localStorage.clear();
    const mine = myRivalCode(DAY);
    noteRivalSent(DAY);
    offerRivalBoard(DAY, CODE);
    expect(offeredRivalBoard(DAY)).toBeNull();
    expect(rivalBoardForFinish(DAY)).toBe(mine);
  });

  it("is the one from the last link opened, and a player's own link offers them nothing", () => {
    offerRivalBoard(DAY, CODE);
    offerRivalBoard(DAY, "another999");
    expect(offeredRivalBoard(DAY)).toBe("another999");
    offerRivalBoard(DAY, null);
    expect(offeredRivalBoard(DAY)).toBeNull();
    offerRivalBoard(DAY, myRivalCode(DAY));
    expect(offeredRivalBoard(DAY)).toBeNull();
  });

  it("is the one that was on screen, whatever another tab has offered, sent or finished since", () => {
    const changes: (() => void)[] = [
      () => offerRivalBoard(DAY, "another999"),
      () => offerRivalBoard(DAY, null),
      () => { myRivalCode(DAY); noteRivalSent(DAY); },
      () => window.localStorage.removeItem(SLOT),
    ];
    for (const change of changes) {
      window.localStorage.clear();
      offerRivalBoard(DAY, CODE);
      change();
      joinRivalBoard(DAY, CODE);
      expect(rivalBoardForFinish(DAY)).toBe(CODE);
    }
    window.localStorage.clear();
    joinRivalBoard(DAY, "no!");
    expect(rivalBoardForFinish(DAY)).toBeNull();
  });

  it.each([
    ["the one on their own dares", () => myRivalCode(DAY)!],
    ["a friend's", () => { joinRivalBoard(DAY, CODE); return CODE; }],
  ])("leaves the next person on this phone nothing of %s, once a game was saved there", (_what, begin) => {
    const first = begin();
    noteBoardSaved(DAY, first);
    expect(joinedRivalBoard(DAY)).toBeNull();
    expect(rivalBoardForFinish(DAY)).toBeNull();
    const second = myRivalCode(DAY);
    expect(second).toMatch(GROUP_CODE_RE);
    expect(second).not.toBe(first);
    expect(rivalBoardForFinish(DAY)).toBe(second);
    offerRivalBoard(DAY, "another999");
    expect(offeredRivalBoard(DAY)).toBe("another999");
    joinRivalBoard(DAY, "another999");
    expect(rivalBoardForFinish(DAY)).toBe("another999");
    // The first game's board is saved to again, for a name or a retry. The second game's stands.
    noteBoardSaved(DAY, first);
    expect(rivalBoardForFinish(DAY)).toBe("another999");
  });

  it("goes with the finished game until it is saved there, and another go gets a board of its own", () => {
    offerRivalBoard(DAY, CODE);
    joinRivalBoard(DAY, CODE);
    noteOpenGame(DAY);
    expect(generateGroupCode()).toBe(CODE);
    expect(generateGroupCode()).toBe(CODE);
    // Some other board's save, or the same code on another day, uses nothing up.
    noteBoardSaved(DAY, "another999");
    noteBoardSaved(NEXT_DAY, CODE);
    expect(generateGroupCode()).toBe(CODE);
    noteBoardSaved(DAY, CODE);
    const second = generateGroupCode();
    expect(second).toMatch(GROUP_CODE_RE);
    expect(second).not.toBe(CODE);
  });

  it.each([
    ["the friend", () => { offerRivalBoard(DAY, CODE); joinRivalBoard(DAY, CODE); }],
    ["the sender", () => { myRivalCode(DAY); noteRivalSent(DAY); }],
  ])("is still there for %s after a save that failed", async (_who, begin) => {
    const realFetch = globalThis.fetch;
    const reply = jest.fn();
    globalThis.fetch = reply as unknown as typeof fetch;
    const entry = { day: DAY, nickname: "Otter", answers: RIGHT, step_times: [9, 9, 9] };
    try {
      begin();
      noteOpenGame(DAY);
      const code = generateGroupCode();
      reply.mockResolvedValueOnce({ ok: false, status: 503, json: async () => ({ detail: "Try again." }) });
      await expect(submitGroupEntry(code, entry)).rejects.toThrow();
      reply.mockRejectedValueOnce(new TypeError("offline"));
      await expect(submitGroupEntry(code, entry)).rejects.toThrow();
      expect(generateGroupCode()).toBe(code);
      reply.mockResolvedValueOnce({ ok: true, status: 200, json: async () => ({ entries: [] }) });
      await submitGroupEntry(code, entry);
      expect(generateGroupCode()).not.toBe(code);
    } finally {
      globalThis.fetch = realFetch;
    }
  });

  it("is read without saying who is asking", async () => {
    const realFetch = globalThis.fetch;
    const reply = jest.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({ entries: [] }) });
    globalThis.fetch = reply as unknown as typeof fetch;
    try {
      await fetchGroupBoard(CODE, DAY);
      expect(reply.mock.calls[0][1]).toEqual({ cache: "no-store", credentials: "omit" });
    } finally {
      globalThis.fetch = realFetch;
    }
  });

  it("leaves every other finished game's code as it was", () => {
    noteOpenGame(DAY);
    expect(generateGroupCode()).toMatch(/^[a-z0-9]{10}$/);
    offerRivalBoard(DAY, CODE);
    expect(generateGroupCode()).not.toBe(CODE);
    joinRivalBoard(DAY, CODE);
    noteOpenGame(null);
    expect(generateGroupCode()).not.toBe(CODE);
  });

  it("belongs to the day of the cards, also for a game finished after midnight in California", () => {
    jest.useFakeTimers({ now: new Date("2024-07-16T06:58:00Z") });
    try {
      noteOpenGame(DAY);
      const mine = myRivalCode(DAY);
      noteRivalSent(DAY);
      jest.setSystemTime(new Date("2024-07-16T07:05:00Z"));
      expect(rivalBoardForFinish(NEXT_DAY)).toBeNull();
      expect(myRivalCode(NEXT_DAY)).not.toBe(mine);
      expect(generateGroupCode()).toBe(mine);
      noteOpenGame(NEXT_DAY);
      expect(generateGroupCode()).not.toBe(mine);
    } finally {
      jest.useRealTimers();
    }
  });

  it.each([
    ["not JSON", "{"],
    ["a list", "[1]"],
    ["nothing", "null"],
    ["a code that is too short", JSON.stringify({ mine: "short", sent: true, joined: "abc" })],
    ["a code with markup in it", JSON.stringify({ mine: "<b>1234</b>", sent: true, joined: "../../admin" })],
    ["something that isn't a code", JSON.stringify({ mine: 1234567890, joined: { code: CODE } })],
  ])("ignores a slot holding %s", (_what, stored) => {
    window.localStorage.setItem(SLOT, stored);
    expect(rivalBoardForFinish(DAY)).toBeNull();
    expect(joinedRivalBoard(DAY)).toBeNull();
    expect(myRivalCode(DAY)).toMatch(/^[a-z0-9]{10}$/);
  });

  it("writes nothing for a day that isn't one", () => {
    expect(myRivalCode("../x")).toBeNull();
    offerRivalBoard("../x", CODE);
    expect(window.localStorage).toHaveLength(0);
  });

  it("lasts as long as the page where nothing can be stored", () => {
    const blocked = jest.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("full");
    });
    const mine = myRivalCode("2024-07-10");
    noteRivalSent("2024-07-10");
    expect(rivalBoardForFinish("2024-07-10")).toBe(mine);
    blocked.mockRestore();
  });

  it("goes when a person clears the game from this browser", () => {
    myRivalCode(DAY);
    clearAllGuessDeviceData();
    expect(window.localStorage.getItem(SLOT)).toBeNull();
  });
});

describe("#15273: who won one card", () => {
  it.each([
    ["ahead on a tap", CARDS[0], 0, 1, "You won by 10 points."],
    ["behind on a tap", CARDS[0], 1, 0, "Your friend won by 10 points."],
    ["behind on a slider, by points and not by distance", CARDS[10], 20, 12, "Your friend won by 8 points."],
    ["ahead by one", CARDS[10], 12, 13, "You won by 1 point."],
    ["both right", CARDS[0], 0, 0, "You and your friend both got it."],
    ["both wrong, the same way", CARDS[0], 1, 1, "You and your friend both missed it."],
    ["both wrong, two ways", CARDS[5], 1, 2, "Neither of you got it."],
  ] as [string, PackCard, number, number, string][])("%s", (_what, card, mine, friend, line) => {
    expect(winnerLine(card, mine, friend)).toBe(line);
  });
});

describe("#15273: a friend dared with one card", () => {
  const realFetch = globalThis.fetch;
  const realScrollTo = window.scrollTo;
  const realShare = (navigator as { share?: unknown }).share;
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot> | null = null;
  let share: jest.Mock;
  let board: { status: number; entries: unknown[] };
  let save: number;
  let served: GamePack;
  const find = (testId: string) => host.querySelector<HTMLElement>(`[data-testid="${testId}"]`);
  const text = (testId: string) => find(testId)?.textContent ?? null;
  const requests = (method: string) =>
    jest
      .mocked(globalThis.fetch)
      .mock.calls.filter(([, init]) => (init?.method ?? "GET") === method)
      .map(([input]) => String(input));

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
    await settle(() => ["card", "guess-home-container", "friend-card"].some((id) => find(id) !== null));
  }

  async function close(): Promise<void> {
    await act(async () => root?.unmount());
    root = null;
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
    for (const lock of ["lock-button", "friend-card-lock"]) if (find(lock)) await click(lock);
    expect(find("reveal")).not.toBeNull();
  }

  beforeEach(() => {
    jest.useFakeTimers({
      doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "queueMicrotask"],
      now: new Date(`${DAY}T19:00:00Z`),
    });
    window.sessionStorage.clear();
    resetVersionsForTests();
    resetDailyFunnelAttributionForTests();
    saveBetCheckAnswer("no");
    window.scrollTo = jest.fn();
    board = { status: 200, entries: [] };
    save = 200;
    served = PACK;
    share = jest.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "share", { configurable: true, value: share });
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const earlier = url.includes("day=2024-07-14");
      if (url.includes("/api/guess/today")) {
        const pack = earlier ? { ...PACK, id: "2024-07-14" } : served;
        return {
          ok: true,
          status: 200,
          json: async () => ({ day: pack.id, today_day: DAY, is_today: !earlier, edition_code: pack.code, pack }),
        } as unknown as Response;
      }
      if (url.includes("/api/guess/groups/")) {
        const status = init?.method === "POST" ? save : board.status;
        return {
          ok: status < 300,
          status,
          json: async () => ({ day: DAY, edition_code: PACK.code, group_code: CODE, entries: board.entries }),
        } as unknown as Response;
      }
      return { ok: true, status: 200, json: async () => ({ entries: [] }) } as unknown as Response;
    }) as typeof fetch;
    host = document.body.appendChild(document.createElement("div"));
  });

  afterEach(async () => {
    if (root) await close();
    host.remove();
    globalThis.fetch = realFetch;
    window.scrollTo = realScrollTo;
    Object.defineProperty(navigator, "share", { configurable: true, value: realShare });
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.replaceState(null, "", "/");
    jest.useRealTimers();
  });

  it.each([
    ["card 1", 1, "next-button"],
    ["a later card", 3, "friend-card-play"],
  ])("sees who won, the three answers and the way to one board on %s", async (_what, card, go) => {
    await open(link(card, 1));
    expect(text("friend-ask")).toContain("Your friend made a call on this one. What's yours?");
    // Nothing gives the answer away before they have given theirs.
    expect(host.textContent).not.toMatch(/71|18/);
    expect(find("friend-strip")).toBeNull();

    await answer(0);
    expect(find("friend-ask")).toBeNull();
    expect(text("friend-compare")).toBe("You won by 10 points.");
    expect(Array.from(find("friend-strip")!.querySelectorAll("dt"), (el) => el.textContent)).toEqual(["You", "Your friend", "Bain Luck 71%"]);
    expect(Array.from(find("friend-strip")!.querySelectorAll("dd"), (el) => el.textContent)).toEqual(["kite record", "lantern parade", "kite record"]);
    expect(text(go)).toBe("Keep score across 4 more cards");
    expect(text("keep-score-note")).toBe("You're on one board once you've both finished all 15.");
    expect(text("ask-a-friend-send")).toBe("Ask another friend");

    // Who won, then the card's words, then the way on, and only then another send.
    const places = ["friend-compare", "friend-strip", "prompt", go, "keep-score-note", "ask-a-friend-send"].map(find);
    places.slice(1).forEach((el, i) => {
      expect(places[i]!.compareDocumentPosition(el!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    });
  });

  // Cards are mostly sent after a miss, so the sender's pick would say what not to tap.
  it.each([
    ["two things", versus, [0, 1]],
    ["above or below", (n: number) => side(n, 84), [0, 1]],
    ["one of four numbers", four, [0, 1, 2, 3]],
    ["one of four names", leader, [0, 1, 2, 3]],
    ["a slider", chance, [7, 12, 50, 88]],
  ] as [string, (n: number, a: number, b: number) => PackCard, number[]][])(
    "never says what the sender picked before the friend has answered: %s",
    async (_what, make, picks) => {
      for (const place of [1, 8]) {
        served = { ...PACK, cards: CARDS.map((card, i) => (i === place - 1 ? make(place, 71, 18) : card)) };
        const messages = picks.map((pick) => dareSending(served, { index: place - 1, pick }, "dare", true).text);
        expect(new Set(messages).size).toBe(1);
        expect(messages[0]).toMatch(/ I made my call\. What's yours\?$/);
        const screens: string[] = [];
        for (const pick of picks) {
          window.localStorage.clear();
          window.sessionStorage.clear();
          resetDailyFunnelAttributionForTests();
          saveBetCheckAnswer("no");
          await open(link(place, pick));
          expect(text("friend-ask")).toContain("Your friend made a call on this one. What's yours?");
          screens.push(host.innerHTML);
          await close();
        }
        // The same page to the letter for every pick: its words, its labels and its aria.
        expect(new Set(screens).size).toBe(1);
      }
    },
  );

  it("keeps the slider and its lock on a short phone's screen, and what the card says to go on", async () => {
    const given = { ...chance(12), flavor: "given", given: { text: "It rained at every parade", percent: 34, label: "Rain", answerLabel: "Kite" } } as ChanceCard;
    served = { ...PACK, cards: CARDS.map((card, i) => (i === 11 ? given : card)) };
    const picture = () => host.querySelector<HTMLElement>('[data-testid="card"] .h-20');
    await open(link(11, 60));
    expect(find("lock-button-sticky")!.className).toBe(GAME_STICKY_CTA_CLASS);
    expect(find("lock-button-sticky")!.contains(find("friend-card-lock"))).toBe(true);
    expect(picture()!.className).toContain("[@media(max-width:767px)_and_(max-height:700px)]:hidden");
    // The four buttons are 44px wide on every phone, so on a narrow one the number gives way.
    expect(find("guess-number")!.className).toContain("100vw");
    // On the shortest phones the words about the card go under the slider, out of its way.
    const words = Array.from(host.querySelectorAll('[data-testid="card"] p')).find((el) => el.textContent === "Context 11");
    expect(words!.className).toContain("[@media(max-height:599px)]:order-last");
    await close();
    await open(link(12, 60));
    // There the fact loses its drawing and its bar, and never its words or its number.
    const dropped = Array.from(find("given")!.querySelectorAll('[class*=":hidden"]'), (el) => el.textContent).join("");
    expect(dropped).toContain("🪁");
    expect(dropped).not.toMatch(/rained|34/);
    expect(find("given")!.className).not.toContain(":hidden");
    expect(text("given")).toMatch(/It rained at every parade.*34%/);
    await close();
    // The day's own slider card has nothing above it to make room for.
    saveGame({
      packId: DAY, phase: "play", index: 10, turn: 0, link: [],
      here: [{ ...emptyEntry(PACK, "You", "here"), guesses: RIGHT.map((answer, i) => (i < 10 ? answer : null)) }],
    });
    await open("/guess");
    if (find("carry-on")) await click("carry-on");
    await settle(() => find("guess-number") !== null);
    expect(picture()!.className).not.toContain(":hidden");
    expect(find("guess-number")!.className).toContain("text-5xl");
  });

  describe("on a phone 667px tall", () => {
    const realRect = HTMLElement.prototype.getBoundingClientRect;
    const realStyle = window.getComputedStyle;
    const realHeight = window.innerHeight;
    /** Where the slider's middle is. The button is 52px tall, and is pinned 65px over the foot of the screen. */
    let slider: number;
    const at = (top: number, height: number) => ({ top, bottom: top + height, left: 0, right: 300, width: 300, height }) as DOMRect;
    const moveTo = async (middle: number, how: string) => {
      slider = middle;
      await act(async () => window.dispatchEvent(new Event(how)));
    };

    beforeEach(() => {
      Object.defineProperty(window, "innerHeight", { configurable: true, value: 667 });
      HTMLElement.prototype.getBoundingClientRect = function rect(this: HTMLElement) {
        if (this instanceof HTMLInputElement && this.type === "range") return at(slider - 20, 40);
        return this.dataset.testid === "lock-button-sticky" ? at(550, 52) : at(0, 0);
      };
      window.getComputedStyle = ((el: HTMLElement, pseudo?: string) =>
        el.dataset?.testid === "lock-button-sticky" ? { position: "sticky", bottom: "65px" } : realStyle.call(window, el, pseudo)) as typeof window.getComputedStyle;
    });
    afterEach(() => {
      HTMLElement.prototype.getBoundingClientRect = realRect;
      window.getComputedStyle = realStyle;
      Object.defineProperty(window, "innerHeight", { configurable: true, value: realHeight });
    });

    it("locks in no answer that is still under the button or off the screen", async () => {
      slider = 700;
      await open(link(11, 60));
      const pinned = () => !find("lock-button-sticky")!.className.split(" ").includes("!static");
      expect(pinned()).toBe(false);
      await moveTo(560, "scroll");
      expect(pinned()).toBe(false);
      await moveTo(540, "scroll");
      expect(pinned()).toBe(true);
      await moveTo(580, "resize");
      expect(pinned()).toBe(false);
      // Opening the notice's details moves the button, and nothing on the page.
      slider = 540;
      await act(async () => {
        document.documentElement.style.setProperty("--consent-banner-height", "1px");
      });
      await settle(pinned);
      expect(pinned()).toBe(true);
      document.documentElement.removeAttribute("style");
    });

    it("leaves the day's own slider card as it was", async () => {
      slider = 700;
      saveGame({
        packId: DAY, phase: "play", index: 10, turn: 0, link: [],
        here: [{ ...emptyEntry(PACK, "You", "here"), guesses: RIGHT.map((answer, i) => (i < 10 ? answer : null)) }],
      });
      await open("/guess");
      if (find("carry-on")) await click("carry-on");
      await settle(() => find("guess-number") !== null);
      expect(find("lock-button-sticky")!.className).toBe(GAME_STICKY_CTA_CLASS);
    });
  });

  it("draws four names in low rows, so the way on fits under them with the privacy notice up", async () => {
    served = { ...PACK, cards: CARDS.map((card, i) => (i === 0 || i === 7 ? leader(i + 1) : card)) };
    for (const place of [1, 8]) {
      window.localStorage.clear();
      window.sessionStorage.clear();
      saveBetCheckAnswer("no");
      await open(link(place, 1));
      await answer(0);
      const rows = Array.from(find("choices")!.children);
      expect(rows).toHaveLength(4);
      for (const row of rows) {
        expect(row.className.split(" ")).toContain("py-1");
        // Low, and no smaller to read.
        expect(row.innerHTML).toContain("text-sm");
        expect(row.innerHTML).toContain("text-base");
      }
      await close();
    }
  });

  it.each([
    ["card 1", 1],
    ["a later card", 3],
  ])("keeps the result short on %s, so the way on is on screen with the percentages", async (_what, card) => {
    await open(link(card, 1));
    expect(host.textContent).toContain(`Context ${card}`);
    await answer(0);
    // One row for their own points and who won, and nothing they have just read.
    expect(find("friend-compare")!.parentElement!.contains(find("reveal-verdict"))).toBe(true);
    // A slider's mark is longer, and then the sentence goes under it instead of into a narrow column.
    expect(find("friend-compare")!.parentElement!.className).toContain("flex-wrap");
    // With large text neither of them is wider than the card.
    expect(find("friend-compare")!.className).toContain("min-w-[min(9rem,100%)]");
    expect(find("reveal-verdict")!.parentElement!.className).toContain("max-w-full");
    expect(host.textContent).not.toContain(`Context ${card}`);
    expect(find("reveal")!.textContent).not.toContain("The world says");
    expect(find("reveal")!.className).toContain("space-y-2");
    expect(find("prompt")!.textContent).toBe(`Synthetic card ${card}`);
  });

  it.each([
    ["long", "Maple Otters take it", "text-xs"],
    ["one-word", "Philadelphia", "text-xs"],
    ["short", "Maple Otters", "text-sm"],
  ])("gives a %s name its own lines and its percentage the line above", async (_what, name, size) => {
    const [first, ...rest] = CARDS;
    served = { ...PACK, cards: [{ ...first, options: [option(name, 71), option("lantern parade", 18)] } as PackCard, ...rest] };
    await open(link(1, 1));
    await answer(0);
    const [, , ours] = Array.from(find("friend-strip")!.children);
    expect(ours.querySelector("dt")!.textContent).toBe("Bain Luck 71%");
    expect(ours.querySelector("dd")!.textContent).toBe(name);
    expect(ours.querySelector("dd")!.className).toContain(size);
    // No cell gets narrower than its longest word, and no name is cut at a line.
    for (const cell of Array.from(find("friend-strip")!.children)) {
      expect(cell.className).toContain("min-w-min");
      expect(cell.className).not.toContain("min-w-0");
      expect(cell.querySelector("dd")!.className).not.toMatch(/line-clamp|truncate|break-all|anywhere/);
    }
    expect(ours.querySelector(".truncate")).toBeNull();
    // On a narrow phone, or with large text, the number goes under the name, and the three under each other.
    expect(ours.querySelector(".whitespace-nowrap")).toBeNull();
    expect(find("friend-strip")!.className).toContain("flex-wrap");
    for (const label of Array.from(find("friend-strip")!.querySelectorAll("dt")).slice(0, 2)) {
      expect(label.className).toContain("text-text-secondary-strong");
    }
  });

  it("cuts a very long name at the same letter in every cell", async () => {
    const [first, ...rest] = CARDS;
    const long = "The Synthetic Harbor Lantern Company sells out every evening";
    served = { ...PACK, cards: [{ ...first, options: [option(long, 71), option("lantern parade", 18)] } as PackCard, ...rest] };
    await open(link(1, 0));
    await answer(0);
    const said = Array.from(find("friend-strip")!.querySelectorAll("dd"), (dd) => dd.textContent);
    expect(said).toEqual(Array(3).fill("The Synthetic Harbor Lantern C…"));
  });

  it.each([
    ["an answer they got", 0],
    ["an answer worth daring somebody with", 1],
  ])("still offers the board to a friend who reloads on card 1's answer: %s", async (_what, mine) => {
    await open(link(1, 1));
    await answer(mine);
    await close();
    await open(link(1, 1));
    if (find("carry-on")) await click("carry-on");
    await settle(() => find("reveal") !== null);
    expect(text("next-button")).toBe("Keep score across 4 more cards");
    expect(text("keep-score-note")).toBe("You're on one board once you've both finished all 15.");
    // One thing to do on this screen, and it isn't a dare of their own.
    expect(find("send-row-button")).toBeNull();
    await click("next-button");
    expect(joinedRivalBoard(DAY)).toBe(CODE);
    expect(text("prompt")).toBe("Synthetic card 2");
  });

  it("offers no board in a game that began at an ad, whatever was offered before it", async () => {
    offerRivalBoard(DAY, CODE);
    saveGame({
      packId: DAY, phase: "reveal", index: 0, turn: 0, link: [], betCheckBeforeCardTwo: true, fromFriendQuestion: true,
      here: [{ ...emptyEntry(PACK, "You", "here"), guesses: CARDS.map((_, i) => (i === 0 ? RIGHT[0] : null)) }],
    });
    await open("/guess");
    if (find("carry-on")) await click("carry-on");
    await settle(() => find("reveal") !== null);
    expect(find("keep-score-note")).toBeNull();
    expect(text("next-button")).not.toContain("Keep score");
  });

  it.each([
    ["one of the five still to answer", 4, "Keep score across 1 more card"],
    ["two still to answer", 3, "Keep score across 2 more cards"],
    ["the five behind them", 5, "Keep score with your friend"],
    ["more than the five behind them", 8, "Keep score with your friend"],
  ])("counts what is left for a friend with %s", async (_what, done, label) => {
    const here = [{ ...emptyEntry(PACK, "You", "here"), guesses: CARDS.map((_, i) => (i < done ? RIGHT[i] : null)) }];
    saveGame({ packId: DAY, phase: "play", index: done, turn: 0, here, link: [] });
    await open(link(10, 1));
    await answer(0);
    expect(text("friend-card-play")).toBe(label);
  });

  it("counts a card of the five answered on an earlier link as answered", async () => {
    await open(link(3, 1));
    await answer(0);
    await close();
    await open(link(4, 1));
    await answer(0);
    expect(text("friend-card-play")).toBe("Keep score across 3 more cards");
  });

  it("counts the five to come from a card past the first five", async () => {
    await open(link(7, 2));
    await answer(0);
    expect(text("friend-compare")).toBe("You won by 15 points.");
    expect(Array.from(find("friend-strip")!.querySelectorAll("dt"), (el) => el.textContent)).toEqual(["You", "Your friend", "Bain Luck"]);
    expect(Array.from(find("friend-strip")!.querySelectorAll("dd"), (el) => el.textContent)).toEqual(["8%", "55%", "8%"]);
    expect(text("friend-card-play")).toBe("Keep score across 5 more cards");
  });

  it("joins only on a real tap, and never from a double tap on the answer", async () => {
    await open(link(3, 1));
    await answer(0);
    expect(offeredRivalBoard(DAY)).toBe(CODE);
    expect(joinedRivalBoard(DAY)).toBeNull();
    await act(async () => find("friend-card-play")?.click());
    expect(joinedRivalBoard(DAY)).toBeNull();
    expect(find("friend-card-answered")).not.toBeNull();
    await click("friend-card-play");
    expect(joinedRivalBoard(DAY)).toBe(CODE);
    await settle(() => find("card") !== null);
    expect(text("prompt")).toBe("Synthetic card 1");
    // Saying yes costs the server nothing. The board gets its first row when somebody finishes.
    expect(requests("POST").filter((url) => !url.includes("funnel"))).toEqual([]);
  });

  it.each([
    ["card 1", 1, "next-button"],
    ["a later card", 3, "friend-card-play"],
  ])("joins the board on the screen from %s, whatever link another tab opened since", async (_what, card, go) => {
    await open(link(card, 1));
    await answer(0);
    offerRivalBoard(DAY, "another999");
    // Also when this page has drawn itself again since.
    await act(async () => root?.render(<GuessPageClient />));
    await click(go);
    expect(joinedRivalBoard(DAY)).toBe(CODE);
  });

  it("offers a later card's own board, whatever link another tab opened before the answer", async () => {
    await open(link(3, 1));
    offerRivalBoard(DAY, "another999");
    await answer(0);
    await click("friend-card-play");
    expect(joinedRivalBoard(DAY)).toBe(CODE);
  });

  it.each([
    ["no board on it", link(3, 1, null)],
    ["a board's code that isn't one", link(3, 1, "no!")],
  ])("goes on to the day's game from a link with %s", async (_what, address) => {
    await open(address);
    await answer(0);
    expect(text("friend-card-play")).toBe("Play today's game");
    expect(find("keep-score-note")).toBeNull();
    expect(text("friend-compare")).toBe("You won by 10 points.");
    expect(offeredRivalBoard(DAY)).toBeNull();
  });

  it("isn't offered a board on an earlier day's card", async () => {
    await open(link(3, 1, CODE, "2024-07-14"));
    await answer(0);
    expect(find("todays-game-link")).not.toBeNull();
    expect(find("keep-score-note")).toBeNull();
    expect(Object.keys(window.localStorage).filter((key) => key.includes("rival"))).toEqual([]);
  });

  it.each([
    ["has a group already", { groupCode: "group12345", joinedGroups: ["group12345"] }],
    ["began at an ad", { betCheckBeforeCardTwo: true }],
  ])("isn't offered one in a game that %s", async (_what, saved) => {
    const here = [{ ...emptyEntry(PACK, "You", "here"), guesses: CARDS.map((_, i) => (i === 0 ? 0 : null)) }];
    saveGame({ packId: DAY, phase: "play", index: 1, turn: 0, here, link: [], ...saved });
    await open(link(3, 1));
    expect(offeredRivalBoard(DAY)).toBeNull();
  });

  const finish = async (from: number, picks = RIGHT) => {
    for (let i = from; i < CARDS.length; i++) {
      if (!find("reveal")) await answer(picks[i]);
      await click("next-button");
      if (find("round-button")) await click("round-button");
    }
    await settle(() => requests("POST").some((url) => url.includes("/api/guess/groups/")));
    return requests("POST").filter((url) => url.includes("/api/guess/groups/"));
  };

  it("lands on the friend's board after all fifteen, when they said yes", async () => {
    await open(link(1, 1));
    await answer(0);
    await click("next-button");
    const posts = await finish(1);
    expect(posts.length).toBeGreaterThan(0);
    for (const url of posts) expect(url).toContain(`/api/guess/groups/${CODE}/entries`);
    expect(loadGame(PACK)?.groupCode).toBe(CODE);
  }, 30_000);

  it("lands the sender on the board their own link carried", async () => {
    await open("/guess?from=start");
    await answer(1);
    await click("send-row-button");
    const sent = new URL((share.mock.calls[0][0] as { url: string }).url).searchParams.get("rival");
    await click("next-button");
    const posts = await finish(1);
    expect(posts.length).toBeGreaterThan(0);
    for (const url of posts) expect(url).toContain(`/api/guess/groups/${sent}/entries`);
  }, 30_000);

  const groupPosts = () => requests("POST").filter((url) => url.includes("/api/guess/groups/"));
  /** Hands the phone over. Left open, the page goes on with the first person's group, and offers no dare. */
  const nextPerson = async () => {
    await click("again-button");
    await close();
    jest.mocked(globalThis.fetch).mockClear();
    share.mockClear();
  };

  it("gives the next person on this phone a board of their own, and their game goes there", async () => {
    await open("/guess?from=start");
    await answer(1);
    await click("send-row-button");
    const first = new URL((share.mock.calls[0][0] as { url: string }).url).searchParams.get("rival");
    await click("next-button");
    await finish(1);
    await settle(() => find("again-button") !== null);
    await nextPerson();

    await open("/guess?from=start");
    await answer(1);
    await click("send-row-button");
    const second = new URL((share.mock.calls[0][0] as { url: string }).url).searchParams.get("rival");
    expect(second).toMatch(GROUP_CODE_RE);
    expect(second).not.toBe(first);
    await click("next-button");
    // Their own answers: the very same fifteen would be taken for the first person's game again.
    await finish(1, [...RIGHT.slice(0, 14), 30]);
    expect(groupPosts().length).toBeGreaterThan(0);
    for (const url of groupPosts()) expect(url).toContain(`/api/guess/groups/${second}/entries`);
  }, 60_000);

  it("lets the next person on this phone take a friend's board, and their game goes there", async () => {
    await open("/guess?from=start");
    // Only offered to them, and never sent.
    await answer(1);
    await click("next-button");
    await finish(1);
    await settle(() => find("again-button") !== null);
    await nextPerson();

    await open(link(1, 1));
    await answer(0);
    expect(text("next-button")).toBe("Keep score across 4 more cards");
    await click("next-button");
    expect(joinedRivalBoard(DAY)).toBe(CODE);
    await finish(1);
    expect(groupPosts().length).toBeGreaterThan(0);
    for (const url of groupPosts()) expect(url).toContain(`/api/guess/groups/${CODE}/entries`);
  }, 60_000);

  it.each([
    ["the friend", link(1, 1), 0, "next-button"],
    ["the sender", "/guess?from=start", 1, "send-row-button"],
  ])("tries the same board again for %s, after a save that failed and a reload", async (_who, address, pick, go) => {
    save = 503;
    await open(address);
    await answer(pick);
    await click(go);
    if (go === "send-row-button") await click("next-button");
    const failed = await finish(1);
    expect(failed.length).toBeGreaterThan(0);
    const code = address.includes("rival") ? CODE : new URL((share.mock.calls[0][0] as { url: string }).url).searchParams.get("rival");
    for (const url of failed) expect(url).toContain(`/api/guess/groups/${code}/entries`);
    await close();

    save = 200;
    jest.mocked(globalThis.fetch).mockClear();
    await open("/guess");
    await settle(() => requests("POST").some((url) => url.includes("/api/guess/groups/")));
    const again = requests("POST").filter((url) => url.includes("/api/guess/groups/"));
    expect(again.length).toBeGreaterThan(0);
    for (const url of again) expect(url).toContain(`/api/guess/groups/${code}/entries`);
    expect(rivalBoardForFinish(DAY)).toBeNull();
  }, 30_000);

  it("keeps a sender on their own board when sharing is blocked and the link is there to copy by hand", async () => {
    Object.defineProperty(navigator, "share", { configurable: true, value: undefined });
    await open("/guess?from=start");
    await answer(1);
    const mine = myRivalCode(DAY);
    expect(JSON.parse(window.localStorage.getItem(SLOT)!).sent).toBeUndefined();
    await click("send-row-button");
    await settle(() => find("send-row-status")?.textContent !== "");
    expect(text("send-row-status")).toContain("Sharing is blocked here.");
    expect(find("send-row-status")!.querySelector("input")!.value).toContain(`rival=${mine}`);
    offerRivalBoard(DAY, CODE);
    expect(offeredRivalBoard(DAY)).toBeNull();
    await click("next-button");
    const posts = await finish(1);
    expect(posts.length).toBeGreaterThan(0);
    for (const url of posts) expect(url).toContain(`/api/guess/groups/${mine}/entries`);
  }, 30_000);

  describe("after five cards", () => {
    const row = (id: number, answers: number[]) => ({ entry_id: id, nickname: `Player ${id}`, answers, step_times: [9, 9, 9], points: 1 });
    const five = async () => {
      await open(link(1, 1));
      await answer(0);
      await click("next-button");
      for (const pick of RIGHT.slice(1, 5)) {
        await answer(pick);
        await click("next-button");
      }
      expect(find("step-end")).not.toBeNull();
      await settle(() => text("rival-score") !== null);
    };
    // 5, 3, 2 and 1 of the first five.
    const got = (right: number) => RIGHT.map((answer, i) => (i < 5 && i >= right ? 1 - answer : answer));
    const named = (id: number, nickname: string, right: number) => ({ ...row(id, got(right)), nickname });

    it("holds no room for the line while the board is on its way", async () => {
      const answerNow = globalThis.fetch;
      let arrive = () => {};
      const waiting = new Promise<void>((resolve) => { arrive = resolve; });
      board = { status: 200, entries: [named(1, "Sam", 3)] };
      globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        if (String(input).includes("/api/guess/groups/")) await waiting;
        return answerNow(input, init);
      }) as typeof fetch;
      await five();
      const empty = Array.from(find("step-end")!.querySelectorAll('[role="status"]:empty'));
      expect(find("rival-score")).toBeNull();
      arrive();
      await settle(() => find("rival-score") !== null);
      // Read out when it arrives: its place was there, with nothing in it.
      expect(empty).toContain(find("rival-score")!.parentElement);
    });

    it.each([
      ["both scores, once the friend has finished", 200, [named(1, "Sam", 3)], "You got 5 of the first 5. On your shared board, Sam\u00a0got\u00a03."],
      ["the best three others, best first", 200, [named(1, "Jo", 2), named(2, "Ash", 1), named(3, "Sam", 3), named(4, "Kit", 5)], "You got 5 of the first 5. On your shared board, Kit\u00a0got\u00a05, Sam\u00a0got\u00a03, Jo\u00a0got\u00a02."],
      ["nobody this player has blocked", 200, [named(1, "  MUTED ", 5), named(2, "Sam", 3)], "You got 5 of the first 5. On your shared board, Sam\u00a0got\u00a03."],
      ["nothing when everyone there is blocked", 200, [named(1, "Muted", 5)], null],
      ["that they are still playing", 200, [], "Your friend's score isn't on your board yet."],
      ["nothing when the board can't be read", 500, [], null],
    ] as [string, number, unknown[], string | null][])("shows %s", async (_what, status, entries, line) => {
      window.localStorage.setItem("bainluck_guess_blocked_names_v1", JSON.stringify(["Muted"]));
      board = { status, entries };
      await five();
      expect(text("rival-score")).toBe(line);
      expect(text("ask-a-friend-send")).toBe("Send your score back");
      // Under the button, so that nothing a finger is on its way to moves when it arrives.
      if (line !== null) {
        expect(find("ask-a-friend-send")!.compareDocumentPosition(find("rival-score")!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      }
      const reads = requests("GET").filter((url) => url.includes("/api/guess/groups/"));
      expect(reads).toHaveLength(1);
      expect(reads[0]).toContain(`/api/guess/groups/${CODE}`);
    });
  });
});
