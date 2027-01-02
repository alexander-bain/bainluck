/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import GuessPageClient from "@/app/guess/GuessPageClient";
import { generateGroupCode, GROUP_CODE_RE } from "@/lib/guess/api";
import { resetDailyFunnelAttributionForTests } from "@/lib/guess/dailyFunnelAttribution";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { winnerLine } from "@/lib/guess/oneQuestion";
import {
  freshGroupCode,
  joinedRivalBoard,
  joinRivalBoard,
  myRivalCode,
  noteOpenGame,
  noteRivalSent,
  offeredRivalBoard,
  offerRivalBoard,
  rivalBoardForFinish,
  type RivalBoard,
} from "@/lib/guess/rivalBoard";
import { clearAllGuessDeviceData, loadGame, saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { ChanceCard, FourCard, GamePack, PackCard, SideCard, VersusCard } from "@/lib/guess/types";
import { resetVersionsForTests } from "@/lib/guess/versions";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2024-07-15";
const NEXT_DAY = "2024-07-16";
const CODE = "friend1234";
const SLOT = `bainluck_guess_rival_v1:${DAY}`;
const theirs: RivalBoard = { code: CODE, index: 2, pick: 0 };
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

  it("is the sender's only once a dare was really sent", () => {
    const mine = myRivalCode(DAY);
    expect(mine).toMatch(GROUP_CODE_RE);
    expect(myRivalCode(DAY)).toBe(mine);
    expect(rivalBoardForFinish(DAY)).toBeNull();
    noteRivalSent(DAY);
    expect(rivalBoardForFinish(DAY)).toBe(mine);
  });

  it("is a friend's only once they said yes", () => {
    offerRivalBoard(DAY, theirs);
    expect(offeredRivalBoard(DAY)).toEqual(theirs);
    expect(joinedRivalBoard(DAY)).toBeNull();
    expect(rivalBoardForFinish(DAY)).toBeNull();
    joinRivalBoard(DAY);
    expect(joinedRivalBoard(DAY)).toEqual(theirs);
    expect(offeredRivalBoard(DAY)).toBeNull();
    expect(rivalBoardForFinish(DAY)).toBe(CODE);
  });

  it("never has both, so a friend's board is not handed to a third person", () => {
    offerRivalBoard(DAY, theirs);
    joinRivalBoard(DAY);
    expect(myRivalCode(DAY)).toBeNull();
    offerRivalBoard(DAY, { ...theirs, code: "someone999" });
    joinRivalBoard(DAY);
    expect(rivalBoardForFinish(DAY)).toBe(CODE);

    window.localStorage.clear();
    const mine = myRivalCode(DAY);
    noteRivalSent(DAY);
    offerRivalBoard(DAY, theirs);
    expect(offeredRivalBoard(DAY)).toBeNull();
    joinRivalBoard(DAY);
    expect(rivalBoardForFinish(DAY)).toBe(mine);
  });

  it("is the one from the last link opened, and a player's own link offers them nothing", () => {
    offerRivalBoard(DAY, theirs);
    offerRivalBoard(DAY, { code: "another999", index: 4, pick: 1 });
    expect(offeredRivalBoard(DAY)).toEqual({ code: "another999", index: 4, pick: 1 });
    offerRivalBoard(DAY, null);
    expect(offeredRivalBoard(DAY)).toBeNull();
    offerRivalBoard(DAY, { ...theirs, code: myRivalCode(DAY)! });
    expect(offeredRivalBoard(DAY)).toBeNull();
  });

  it("goes with the finished game once, and another go gets a board of its own", () => {
    offerRivalBoard(DAY, theirs);
    joinRivalBoard(DAY);
    noteOpenGame(DAY);
    expect(generateGroupCode()).toBe(CODE);
    const second = generateGroupCode();
    expect(second).toMatch(GROUP_CODE_RE);
    expect(second).not.toBe(CODE);
  });

  it("leaves every other finished game's code as it was", () => {
    noteOpenGame(DAY);
    expect(generateGroupCode()).toMatch(/^[a-z0-9]{10}$/);
    myRivalCode(DAY);
    offerRivalBoard(DAY, theirs);
    expect(generateGroupCode()).not.toBe(CODE);
    expect(window.localStorage.getItem(SLOT)).not.toContain("used");
    joinRivalBoard(DAY);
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
    ["a code that is too short", JSON.stringify({ mine: "short", sent: true, joined: { ...theirs, code: "abc" } })],
    ["a code with markup in it", JSON.stringify({ mine: "<b>1234</b>", sent: true, joined: { ...theirs, code: "../../admin" } })],
    ["a card that isn't there", JSON.stringify({ joined: { ...theirs, index: 15 } })],
    ["an answer in words", JSON.stringify({ joined: { ...theirs, pick: "0" } })],
    ["a board with no card", JSON.stringify({ joined: { code: CODE } })],
  ])("ignores a slot holding %s", (_what, stored) => {
    window.localStorage.setItem(SLOT, stored);
    expect(rivalBoardForFinish(DAY)).toBeNull();
    expect(joinedRivalBoard(DAY)).toBeNull();
    expect(myRivalCode(DAY)).toMatch(/^[a-z0-9]{10}$/);
  });

  it("writes nothing for a day that isn't one", () => {
    expect(myRivalCode("../x")).toBeNull();
    offerRivalBoard("../x", theirs);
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
    share = jest.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "share", { configurable: true, value: share });
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const earlier = url.includes("day=2024-07-14");
      if (url.includes("/api/guess/today")) {
        const pack = earlier ? { ...PACK, id: "2024-07-14" } : PACK;
        return {
          ok: true,
          status: 200,
          json: async () => ({ day: pack.id, today_day: DAY, is_today: !earlier, edition_code: pack.code, pack }),
        } as unknown as Response;
      }
      if (url.includes("/api/guess/groups/")) {
        return {
          ok: board.status < 300,
          status: board.status,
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
    expect(text("friend-ask")).toContain("Your friend said “lantern parade.” What do you think?");
    // Nothing gives the answer away before they have given theirs.
    expect(host.textContent).not.toMatch(/71|18/);
    expect(find("friend-strip")).toBeNull();

    await answer(0);
    expect(find("friend-ask")).toBeNull();
    expect(text("friend-compare")).toBe("You won by 10 points.");
    expect(Array.from(find("friend-strip")!.querySelectorAll("dt"), (el) => el.textContent)).toEqual(["You", "Your friend", "Bain Luck"]);
    expect(Array.from(find("friend-strip")!.querySelectorAll("dd"), (el) => el.textContent)).toEqual(["kite record", "lantern parade", "kite record71%"]);
    expect(text(go)).toBe("Keep score across 4 more cards");
    expect(text("keep-score-note")).toBe("Finish all 15 and you both land on one board.");
    expect(text("ask-a-friend-send")).toBe("Ask another friend");

    // Who won, then the card's words, then the way on, and only then another send.
    const places = ["friend-compare", "friend-strip", "prompt", go, "keep-score-note", "ask-a-friend-send"].map(find);
    places.slice(1).forEach((el, i) => {
      expect(places[i]!.compareDocumentPosition(el!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    });
  });

  it("counts the five to come from a card past the first five", async () => {
    await open(link(7, 2));
    await answer(0);
    expect(text("friend-compare")).toBe("You won by 15 points.");
    expect(Array.from(find("friend-strip")!.querySelectorAll("dd"), (el) => el.textContent)).toEqual(["8%", "55%", "8%"]);
    expect(text("friend-card-play")).toBe("Keep score across 5 more cards");
  });

  it("joins only on a real tap, and never from a double tap on the answer", async () => {
    await open(link(3, 1));
    await answer(0);
    expect(offeredRivalBoard(DAY)).toEqual({ code: CODE, index: 2, pick: 1 });
    expect(joinedRivalBoard(DAY)).toBeNull();
    await act(async () => find("friend-card-play")?.click());
    expect(joinedRivalBoard(DAY)).toBeNull();
    expect(find("friend-card-answered")).not.toBeNull();
    await click("friend-card-play");
    expect(joinedRivalBoard(DAY)?.code).toBe(CODE);
    await settle(() => find("card") !== null);
    expect(text("prompt")).toBe("Synthetic card 1");
    // Saying yes costs the server nothing. The board gets its first row when somebody finishes.
    expect(requests("POST").filter((url) => !url.includes("funnel"))).toEqual([]);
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

  const finish = async (from: number) => {
    for (let i = from; i < CARDS.length; i++) {
      if (!find("reveal")) await answer(RIGHT[i]);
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

  it("leaves a dare that was never sent off the board", async () => {
    await open("/guess?from=start");
    await answer(1);
    expect(find("send-row-button")).not.toBeNull();
    const shown = JSON.parse(window.localStorage.getItem(SLOT) ?? "{}").mine;
    expect(shown).toMatch(GROUP_CODE_RE);
    await click("next-button");
    const posts = await finish(1);
    expect(posts.length).toBeGreaterThan(0);
    for (const url of posts) expect(url).not.toContain(shown);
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
      await settle(() => text("rival-score") !== "");
    };
    const friendRow = row(1, [1, ...RIGHT.slice(1, 4), 1 - RIGHT[4], ...RIGHT.slice(5)]);

    it.each([
      ["both scores, once the friend has finished", 200, [friendRow], "After 5 cards: you 5, your friend 3."],
      ["that one score, with a stranger to the card on the board", 200, [friendRow, row(2, RIGHT)], "After 5 cards: you 5, your friend 3."],
      ["that they are still playing", 200, [], "Your friend hasn't finished yet."],
      ["nothing when two rows could be the friend", 200, [friendRow, row(2, friendRow.answers)], null],
      ["nothing when the board can't be read", 500, [], null],
    ] as [string, number, unknown[], string | null][])("shows %s", async (_what, status, entries, line) => {
      board = { status, entries };
      await five();
      expect(text("rival-score")).toBe(line);
      expect(text("ask-a-friend-send")).toBe("Send your score back");
      const reads = requests("GET").filter((url) => url.includes("/api/guess/groups/"));
      expect(reads).toHaveLength(1);
      expect(reads[0]).toContain(`/api/guess/groups/${CODE}`);
    });
  });
});
