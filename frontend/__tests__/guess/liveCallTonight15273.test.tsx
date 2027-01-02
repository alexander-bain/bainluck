/**
 * @jest-environment jsdom
 *
 * #15273 — one live call for tonight: on the results screen after the card to send, and under the
 * score after card 5, where a paid ad's visitor does not get it. Groups and a phone that is passed
 * round never do.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/hooks", () => ({ usePageTracking: jest.fn(), useScrollDepth: jest.fn(), useEngagementTime: jest.fn() }));
jest.mock("@/lib/analytics/core", () => ({ trackEvent: jest.fn() }));
// A link's own `prefetch` leaves no mark on the page, so it is written on it here.
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ prefetch, ...props }: React.ComponentProps<"a"> & { prefetch?: boolean }) => <a {...props} data-prefetch={String(prefetch)} />,
}));
/** What a test puts over the real game's own state. */
let mockDaily: Record<string, unknown> = {};
jest.mock("@/app/guess/useDailyGame", () => {
  const real = jest.requireActual("@/app/guess/useDailyGame");
  return { ...real, useDailyGame: (props: unknown) => ({ ...real.useDailyGame(props), ...mockDaily }) };
});

import ChanceGame from "@/app/guess/ChanceGame";
import LiveCallTonight from "@/app/guess/LiveCallTonight";
import { emptyEntry, fullGuess, isTap } from "@/lib/guess/engine";
import { LIVE_CALL_STORE, readLiveCalls, resetLiveCallsForTests } from "@/lib/guess/liveCall";
import { questionInWords } from "@/lib/guess/oneQuestion";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer, saveGame, type SavedGame } from "@/lib/guess/storage";
import type { GamePack, PackCard, PlayerEntry } from "@/lib/guess/types";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2024-07-15";
/** Noon in the Pacific. The suite's reader is in UTC, where it is 7 in the evening. */
const NOON = Date.parse(`${DAY}T19:00:00Z`);
const PACK: GamePack = {
  ...GUESS_PACK,
  id: DAY,
  code: "fx1",
  cards: GUESS_PACK.cards.map(
    (card, i) => ({ ...card, id: `${DAY}-c${i + 1}`, prompt: `Synthetic card ${i + 1}`, short: `Card ${i + 1}`, context: `Context ${i + 1}` }) as PackCard,
  ),
};

const game = (id: number, more: Record<string, unknown> = {}) => ({
  event_id: id,
  sport: "basketball_nba",
  sport_name: "NBA",
  starts_at: `${DAY}T22:30:00Z`,
  home: { name: `Harbor Gulls ${id}`, percent: 61, display: "61%" },
  away: { name: `Cedar Foxes ${id}`, percent: 39, display: "39%" },
  href: `/events/${id}`,
  ...more,
});
/** Game 1's teams as the server names them, once it has no chance to give. */
const TEAMS = {
  home: { name: "Harbor Gulls 1", percent: null, display: null },
  away: { name: "Cedar Foxes 1", percent: null, display: null },
};
const PULSE = {
  day: DAY,
  items: [
    { card_id: "c1", market_id: 9001, outcome_name: "Yes", title: "Synthetic card 1", status: "moved", frozen_percent: 40, frozen_display: "40%", now_percent: 52, now_display: "52%", delta_pp: 12, closes_at: null, href: "/futures/9001" },
  ],
};

let games: unknown[] | null;
let state: Record<string, unknown> | null;
/** The list of games is not answered before this. */
let held: Promise<void> | null;
let asked: string[];
const reply = (body: unknown, status = 200) => ({ ok: status === 200, status, json: async () => body, text: async () => JSON.stringify(body) });

const origFetch = globalThis.fetch;
let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  jest.useFakeTimers({
    now: NOON,
    doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "queueMicrotask"],
  });
  window.localStorage.clear();
  window.sessionStorage.clear();
  resetLiveCallsForTests();
  saveBetCheckAnswer("no");
  window.scrollTo = jest.fn();
  window.history.replaceState(null, "", "/guess");
  games = [game(1), game(2), game(3), game(4)];
  state = null;
  held = null;
  mockDaily = {};
  asked = [];
  globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input).replace(/^.*\/api/, "/api");
    asked.push(`${init?.method ?? "GET"} ${url}`);
    if (url.endsWith("/live-calls/tonight")) await held;
    if (url.endsWith("/live-calls/tonight")) return games ? reply({ games }) : reply({}, 503);
    if (url.includes("/live-calls/")) return state ? reply(state) : reply({}, 503);
    if (url.includes("/live-pulse")) return reply(PULSE);
    return reply({ entries: [], items: [], total_count: 0 });
  }) as unknown as typeof fetch;
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  globalThis.fetch = origFetch;
  jest.useRealTimers();
});

const find = (id: string) => host.querySelector<HTMLElement>(`[data-testid="${id}"]`);
const text = (id: string) => find(id)?.textContent ?? null;
const shown = () => find("live-call-tonight")?.dataset.state ?? null;
const calls = () => asked.filter((one) => one.includes("live-calls"));

async function settle() {
  for (let i = 0; i < 12; i += 1) await act(async () => Promise.resolve());
}
async function show(node: React.ReactNode) {
  await act(async () => root.render(node));
  await settle();
}
/** A fresh page on the same browser. */
async function reopen(node: React.ReactNode) {
  await act(async () => root.unmount());
  root = createRoot(host);
  await show(node);
}
async function tap(id: string, wait = 1000) {
  jest.setSystemTime(Date.now() + wait);
  const el = find(id);
  if (!el) throw new Error(`Nothing to tap: ${id}`);
  el.focus();
  await act(async () => el.click());
  await settle();
}

const guesses = PACK.cards.map(fullGuess);
const offer = <LiveCallTonight pack={PACK} guesses={guesses} />;

describe("the offer", () => {
  it("shows three games, each with its start in the reader's zone and both teams' chances", async () => {
    await show(offer);
    expect(find("live-call-tonight")?.querySelector("h2")?.textContent).toBe("Put 1 live call on tonight");
    expect(text("live-call-tonight")).toContain("Tap who you think wins. Come back tomorrow to see how you did.");
    expect(host.querySelectorAll('[data-testid^="live-call-game-"]')).toHaveLength(3);
    expect(text("live-call-game-1")).toBe("NBA · Starts 10:30\u00a0PM\u00a0UTCCedar Foxes 139%Harbor Gulls 161%");
    for (const button of find("live-call-tonight")!.querySelectorAll("button")) {
      expect(button.className).toContain("min-h-[52px]");
      expect(button.className).not.toMatch(/truncate|line-clamp/);
    }
    // Side by side only where both have the room, so that large text doesn't break a name in two.
    for (const pair of find("live-call-tonight")!.querySelectorAll('[role="group"]')) {
      expect(pair.className).toContain("grid-cols-[repeat(auto-fit,minmax(min(100%,8.5rem),1fr))]");
    }
  });

  it("keeps nothing until a team is tapped, and then only in this browser", async () => {
    await show(offer);
    expect(window.localStorage.getItem(LIVE_CALL_STORE)).toBeNull();
    await tap("live-call-2-home");
    expect(readLiveCalls()).toMatchObject([{ event_id: 2, side: "home", name: "Harbor Gulls 2", percent_display: "61%", day: DAY }]);
    expect(text("live-call-made")).toBe("Your call: Harbor Gulls 2, 61%.");
    expect(text("live-call-detail")).toBe("Cedar Foxes 2 vs Harbor Gulls 2. Starts 10:30\u00a0PM\u00a0UTC.");
    expect(find("live-call-open")?.getAttribute("href")).toBe("/events/2");
    expect(find("live-call-open")?.dataset.prefetch).toBe("false");
    expect(calls()).toEqual(["GET /api/guess/daily/live-calls/tonight"]);
  });

  it("is not there with no games, on a failure, or when every game has started", async () => {
    for (const none of [[], null, [game(1, { starts_at: `${DAY}T18:59:00Z` })]]) {
      games = none;
      const onShown = jest.fn();
      await reopen(<LiveCallTonight pack={PACK} guesses={guesses} onShown={onShown} />);
      expect(host.innerHTML).toBe("");
      expect(onShown.mock.calls).toEqual([[false]]);
    }
  });

  it("takes no call for a game that started while the page was open", async () => {
    games = [game(1, { starts_at: `${DAY}T19:10:00Z` }), game(2)];
    await show(offer);
    await tap("live-call-1-home", 11 * 60_000);
    expect(readLiveCalls()).toEqual([]);
    expect(find("live-call-game-1")).toBeNull();
    expect(find("live-call-game-2")).not.toBeNull();
  });
});

describe("a call already made", () => {
  it("can be changed until the start, and is one call and not two", async () => {
    await show(offer);
    await tap("live-call-1-away");
    await reopen(offer);
    expect(shown()).toBe("called");
    expect(calls()).toHaveLength(1);
    await tap("live-call-change");
    expect(find("live-call-1-away")?.getAttribute("aria-pressed")).toBe("true");
    expect(find("live-call-1-home")?.getAttribute("aria-pressed")).toBe("false");
    await tap("live-call-3-home");
    expect(text("live-call-made")).toBe("Your call: Harbor Gulls 3, 61%.");
    expect(readLiveCalls()).toHaveLength(1);
  });

  it("does not take the second half of a double tap on a team for a tap on Change", async () => {
    await show(offer);
    await tap("live-call-1-away");
    await tap("live-call-change", 100);
    expect(shown()).toBe("called");
    expect(calls()).toHaveLength(1);
    await tap("live-call-change");
    expect(shown()).toBe("offer");
  });

  it("stays when there is nothing to change it to", async () => {
    await show(offer);
    await tap("live-call-1-away");
    games = [];
    await tap("live-call-change");
    expect(text("live-call-made")).toBe("Your call: Cedar Foxes 1, 39%.");
    expect(text("live-call-tonight")).toContain("No other games to show right now.");
  });

  it("is still named while it is being changed, with a way back to it", async () => {
    await show(offer);
    expect(find("live-call-now")).toBeNull();
    await tap("live-call-1-away");
    // Its own game is no longer listed, as in the last minutes before the start.
    games = [game(2), game(3)];
    await tap("live-call-change");
    expect(shown()).toBe("offer");
    expect(find("live-call-game-1")).toBeNull();
    expect(text("live-call-now")).toBe("Your call now: Cedar Foxes 1, 39%.Keep it");
    // With large text the button goes under the words, and doesn't squeeze them to a letter a line.
    expect(find("live-call-now")!.className).toContain("flex-wrap");
    expect(find("live-call-now")!.querySelector("p")!.className).toContain("basis-36");
    expect(find("live-call-keep")?.className).toContain("min-h-[44px]");
    await tap("live-call-keep");
    expect(shown()).toBe("called");
    expect(text("live-call-made")).toBe("Your call: Cedar Foxes 1, 39%.");
    expect(readLiveCalls()).toMatchObject([{ event_id: 1, side: "away" }]);
    // It can be changed again, for what is listed then and not for what was listed before.
    games = [game(5)];
    let answerGames = () => {};
    held = new Promise((done) => (answerGames = done));
    await tap("live-call-change");
    expect(find("live-call-game-2")).toBeNull();
    await act(async () => answerGames());
    await settle();
    expect(find("live-call-game-5")).not.toBeNull();
  });

  it("is among the three games to change to, wherever the server lists it", async () => {
    games = [game(4)];
    await show(offer);
    await tap("live-call-4-away");
    games = [game(1), game(2), game(3), game(4)];
    await tap("live-call-change");
    expect(find("live-call-4-away")?.getAttribute("aria-pressed")).toBe("true");
    expect(host.querySelectorAll('[data-testid^="live-call-game-"]')).toHaveLength(3);
  });

  it("can't be changed after the start, and says what came of it", async () => {
    await show(offer);
    await tap("live-call-1-away");
    jest.setSystemTime(Date.parse(`${DAY}T22:31:00Z`));
    state = { event_id: 1, status: "live", winner: null, starts_at: null, ...TEAMS };
    await reopen(offer);
    expect(text("live-call-detail")).toBe("Cedar Foxes 1 vs Harbor Gulls 1. The game is on.");
    expect(readLiveCalls()[0]).not.toHaveProperty("told");
    asked = asked.slice(0, 1);
    state = { event_id: 1, status: "settled", winner: "away", starts_at: null, ...TEAMS };
    await reopen(offer);
    expect(find("live-call-change")).toBeNull();
    expect(text("live-call-detail")).toBe("Cedar Foxes 1 vs Harbor Gulls 1. Cedar Foxes 1 won.");
    expect(calls().slice(1)).toEqual(["GET /api/guess/daily/live-calls/1"]);
    // They have read it here, so tomorrow it is no news.
    expect(readLiveCalls()[0].told).toBe(DAY);
    for (const [more, words] of [
      [{ status: "settled", winner: "home" }, "Harbor Gulls 1 won."],
      [{ status: "settled", winner: "draw" }, "It ended in a draw."],
      [
        { status: "live", winner: null, home: { name: "Harbor Gulls 1", percent: 64, display: "64%" }, away: { name: "Cedar Foxes 1", percent: 36, display: "36%" } },
        "Cedar Foxes 1 now 36%.",
      ],
    ] as const) {
      state = { event_id: 1, starts_at: null, ...TEAMS, ...more };
      await reopen(offer);
      expect(text("live-call-detail")).toBe(`Cedar Foxes 1 vs Harbor Gulls 1. ${words}`);
    }
    state = null;
    await reopen(offer);
    expect(text("live-call-detail")?.trim()).toBe("Cedar Foxes 1 vs Harbor Gulls 1.");
  });
});

describe("a game whose home and away were corrected after the call", () => {
  const SWAPPED = {
    home: { name: "Cedar Foxes 1", percent: 72, display: "72%" },
    away: { name: "Harbor Gulls 1", percent: 28, display: "28%" },
  };
  const started = () => jest.setSystemTime(Date.parse(`${DAY}T22:31:00Z`));

  it.each([
    [{ status: "live", winner: null }, "Harbor Gulls 1 now 28%."],
    [{ status: "settled", winner: "home" }, "Cedar Foxes 1 won."],
    [{ status: "settled", winner: "away" }, "Harbor Gulls 1 won."],
  ])("says how their own team stands: %o", async (more, words) => {
    await show(offer);
    await tap("live-call-1-home");
    started();
    state = { event_id: 1, starts_at: null, ...SWAPPED, ...more };
    await reopen(offer);
    expect(text("live-call-detail")).toBe(`Harbor Gulls 1 vs Cedar Foxes 1. ${words}`);
  });

  it("marks their own team among the games to change to", async () => {
    await show(offer);
    await tap("live-call-1-home");
    games = [game(1, SWAPPED), game(2)];
    await tap("live-call-change");
    expect(find("live-call-1-away")?.textContent).toBe("Harbor Gulls 128%");
    expect(find("live-call-1-away")?.getAttribute("aria-pressed")).toBe("true");
    expect(find("live-call-1-home")?.getAttribute("aria-pressed")).toBe("false");
    expect(document.activeElement).toBe(find("live-call-1-away"));
  });

  it("marks neither team, tells no result and keeps it to tell, when they are not the same two teams", async () => {
    const other = { ...SWAPPED, home: { name: "Oak Hens", percent: 72, display: "72%" } };
    await show(offer);
    await tap("live-call-1-home");
    games = [game(1, other), game(2)];
    await tap("live-call-change");
    for (const side of ["home", "away"]) expect(find(`live-call-1-${side}`)?.getAttribute("aria-pressed")).toBe("false");
    await tap("live-call-keep");
    started();
    state = { event_id: 1, status: "settled", winner: "home", starts_at: null, ...other };
    await reopen(offer);
    expect(text("live-call-detail")?.trim()).toBe("Cedar Foxes 1 vs Harbor Gulls 1.");
    expect(readLiveCalls()[0]).not.toHaveProperty("told");
  });
});

it("is not told by a result that they never scrolled to", async () => {
  await show(offer);
  await tap("live-call-1-away");
  jest.setSystemTime(Date.parse(`${DAY}T22:31:00Z`));
  state = { event_id: 1, status: "settled", winner: "away", starts_at: null, ...TEAMS };
  const watched: Element[] = [];
  Object.assign(globalThis, { IntersectionObserver: class { observe(el: Element) { watched.push(el); } disconnect() {} } });
  try {
    await reopen(offer);
    expect(watched).toEqual([find("live-call-detail")]);
    expect(readLiveCalls()[0]).not.toHaveProperty("told");
  } finally {
    delete (globalThis as { IntersectionObserver?: unknown }).IntersectionObserver;
  }
});

describe("for somebody who can't see or can't tap", () => {
  const panel = () => find("live-call-tonight");

  it("keeps the place: the panel after a pick, the called team after Change, the panel after Keep it", async () => {
    await show(offer);
    expect(document.activeElement).toBe(document.body);
    await tap("live-call-1-away");
    expect(document.activeElement).toBe(panel());
    expect(panel()?.tabIndex).toBe(-1);
    expect(panel()?.getAttribute("aria-label")).toBe("Your live call");
    await tap("live-call-change");
    expect(document.activeElement).toBe(find("live-call-1-away"));
    await tap("live-call-keep");
    expect(document.activeElement).toBe(panel());
    await tap("live-call-change");
    await tap("live-call-2-home");
    expect(document.activeElement).toBe(panel());
  });

  it("goes to the panel when the called team is not among the games to change to", async () => {
    await show(offer);
    await tap("live-call-1-away");
    games = [game(2)];
    await tap("live-call-change");
    expect(find("live-call-1-away")).toBeNull();
    expect(document.activeElement).toBe(panel());
  });

  it("takes no focus when the page opens, or from what they went on to while the games load", async () => {
    await show(offer);
    await tap("live-call-1-away");
    await reopen(<>{offer}<button data-testid="elsewhere">Elsewhere</button></>);
    expect(shown()).toBe("called");
    expect(document.activeElement).toBe(document.body);
    let answerGames = () => {};
    held = new Promise((done) => (answerGames = done));
    await tap("live-call-change");
    expect(document.activeElement).toBe(find("live-call-change"));
    find("elsewhere")!.focus();
    await act(async () => answerGames());
    await settle();
    expect(shown()).toBe("offer");
    expect(document.activeElement).toBe(find("elsewhere"));
  });

  it("says the call in a part of the page that was there before it", async () => {
    await show(offer);
    const status = host.querySelector('[role="status"]');
    expect(status?.textContent).toBe("");
    await tap("live-call-1-away");
    expect(status?.textContent).toContain("Your call: Cedar Foxes 1, 39%.");
    await tap("live-call-change");
    expect(status?.textContent).toBe("");
    await tap("live-call-keep");
    expect(status?.textContent).toContain("Your call: Cedar Foxes 1, 39%.");
    expect(Array.from(host.querySelectorAll('[role="status"]'))).toEqual([status]);
  });
});

// --- where it is ------------------------------------------------------------------------------

/** Right on every card but those in `missed`. */
function player(name = "You", missed: number[] = []): PlayerEntry {
  const entry = emptyEntry(PACK, name, "here");
  entry.guesses = PACK.cards.map((card, i) => {
    const right = fullGuess(card);
    return missed.includes(i) ? (isTap(card) && right === 0 ? 1 : 0) : right;
  });
  entry.times = [10, 15, 20];
  return entry;
}
const saved = (more: Partial<SavedGame> = {}) =>
  saveGame({ packId: DAY, groupCode: null, phase: "results", index: 14, turn: 0, here: [player()], link: [], ...more } as SavedGame);
const follows = (first: string, then: string) =>
  Boolean(find(first)!.compareDocumentPosition(find(then)!) & Node.DOCUMENT_POSITION_FOLLOWING);

describe("the screen after card 15", () => {
  it("is the result, one card to send, tonight's call, then the boards and the rest", async () => {
    saved({ here: [player("You", [12])] });
    await show(<ChanceGame pack={PACK} isToday />);
    expect(shown()).toBe("offer");
    expect(follows("results-hero-summary", "share")).toBe(true);
    expect(find("share")!.nextElementSibling).toBe(find("live-call-tonight"));
    for (const later of ["public-board", "your-cards", "results-more-details"]) {
      if (find(later)) expect(follows("live-call-tonight", later)).toBe(true);
    }
    expect(find("results-more-details")).not.toBeNull();
    // Both say to come back tomorrow, so only one of them does.
    expect(find("live-calls-pulse-card")).toBeNull();
  });

  it("dares a friend with the card that was missed, or else with the best one", async () => {
    saved({ here: [player("You", [12])] });
    await show(<ChanceGame pack={PACK} isToday />);
    expect(text("share-highlight-panel")).toContain("Your hardest card. Would a friend get it?This link has only this card and your pick, never your score.");
    expect(text("share-highlight-panel")).toContain("Synthetic card 13");
    expect(text("ask-a-friend-send")).toBe("Stump a friend on this one");
    // The message doesn't say what was picked: on a missed card that gives the answer away.
    const send = jest.fn(async (_data: ShareData) => undefined);
    Object.defineProperty(navigator, "share", { value: send, configurable: true });
    await tap("ask-a-friend-send");
    delete (navigator as { share?: unknown }).share;
    expect(send.mock.calls[0][0].text).toBe(`${questionInWords(PACK.cards[12])} I made my call. What's yours?`);
    saved();
    await reopen(<ChanceGame pack={PACK} isToday />);
    expect(text("share-highlight-panel")).toContain("Your best call. Would a friend get it?");
  });

  it("keeps the day's moving numbers when there is no game to offer", async () => {
    games = [];
    saved();
    await show(<ChanceGame pack={PACK} isToday />);
    expect(shown()).toBeNull();
    expect(find("live-calls-pulse-card")).not.toBeNull();
  });

  it("does not show the day's moving numbers for a moment while the games load", async () => {
    let answerGames = () => {};
    held = new Promise((done) => (answerGames = done));
    saved();
    await show(<ChanceGame pack={PACK} isToday />);
    expect(find("results")).not.toBeNull();
    expect(calls()).toHaveLength(1);
    expect(find("live-calls-pulse-card")).toBeNull();
    expect(asked.filter((one) => one.includes("live-pulse"))).toEqual([]);
    await act(async () => answerGames());
    await settle();
    expect(shown()).toBe("offer");
    expect(asked.filter((one) => one.includes("live-pulse"))).toEqual([]);
  });

  it("shows a call made after card 5 there, and no second offer", async () => {
    await show(offer);
    await tap("live-call-1-away");
    saved();
    await reopen(<ChanceGame pack={PACK} isToday />);
    expect(shown()).toBe("called");
    expect(host.querySelectorAll('[data-testid^="live-call-game-"]')).toHaveLength(0);
    expect(calls()).toHaveLength(1);
    expect(find("live-calls-pulse-card")).toBeNull();
  });

  it("is the same for a paid ad's visitor: both halves of every ad test see it alike", async () => {
    saved({ betCheckBeforeCardTwo: true, here: [player("You", [12])] });
    await show(<ChanceGame pack={PACK} isToday />);
    expect(text("share-highlight-panel")).toContain("Your hardest card. Would a friend get it?");
    expect(text("ask-a-friend-send")).toBe("Stump a friend on this one");
    expect(find("share")!.nextElementSibling).toBe(find("live-call-tonight"));
    expect(shown()).toBe("offer");
    expect(find("live-calls-pulse-card")).toBeNull();
    const before = asked.length;
    await tap("live-call-1-home");
    expect(shown()).toBe("called");
    // Nothing is counted or sent for it.
    expect(asked).toHaveLength(before);
  });

  it.each([
    ["two people on one phone", { here: [player("Ann"), player("Bo")] }, {}],
    ["an earlier day", {}, { isToday: false }],
    ["an old set", { packId: "legacy-set" }, { pack: { ...PACK, id: "legacy-set" }, isLegacyPack: true }],
  ])("has no call for %s, and asks for no games", async (_who, more, props) => {
    saved(more as Partial<SavedGame>);
    await show(<ChanceGame pack={PACK} isToday {...props} />);
    // An old set opens on its first screen, with the finished game behind a button.
    if (find("carry-on")) await tap("carry-on");
    expect(find("results")).not.toBeNull();
    expect(shown()).toBeNull();
    expect(calls()).toEqual([]);
    expect(find("live-calls-pulse-card") !== null).toBe(!("isLegacyPack" in props));
  });
});

describe("the screen after card 5", () => {
  const firstCards = (count: number, name = "You") => {
    const entry = player(name);
    entry.guesses = entry.guesses.map((guess, i) => (i < count ? guess : null));
    return entry;
  };
  async function stepEnd(more: Partial<SavedGame> = {}, props = {}) {
    saved({ phase: "round", index: 4, here: [firstCards(5)], ...more });
    await show(<ChanceGame pack={PACK} isToday {...props} />);
    await tap("carry-on");
  }

  it("has the call below the score, the way on and the charts", async () => {
    await stepEnd();
    expect(find("step-end")?.dataset.step).toBe("1");
    expect(shown()).toBe("offer");
    expect(follows("round-button", "live-call-tonight")).toBe(true);
    expect(follows("step-end-graphs", "live-call-tonight")).toBe(true);
    // The pinned button belongs to the screen above, so it can't come to rest on a team.
    expect(find("step-end")!.contains(find("live-call-tonight"))).toBe(false);
    await tap("live-call-1-home");
    expect(shown()).toBe("called");
    await tap("round-button");
    expect(shown()).toBeNull();
  });

  it("has only the call, and no second offer, when one was already made today", async () => {
    await show(offer);
    await tap("live-call-1-away");
    asked = [];
    await act(async () => root.unmount());
    root = createRoot(host);
    await stepEnd();
    expect(shown()).toBe("called");
    expect(text("live-call-made")).toBe("Your call: Cedar Foxes 1, 39%.");
    expect(host.querySelectorAll('[data-testid^="live-call-game-"]')).toHaveLength(0);
    expect(calls()).toEqual([]);
  });

  it("has none when the day's cards were changed after the answers", async () => {
    saved({ phase: "round", index: 4, here: [firstCards(5)] });
    await show(<ChanceGame pack={PACK} isToday />);
    mockDaily = { packChanged: true };
    await tap("carry-on");
    expect(find("step-end")?.dataset.step).toBe("1");
    expect(shown()).toBeNull();
    expect(calls()).toEqual([]);
  });

  it.each([
    ["a paid ad's visitor", { betCheckBeforeCardTwo: true }, {}],
    ["a group", { groupCode: "abc" }, {}],
    ["two people on one phone", { here: [firstCards(5, "Ann"), firstCards(5, "Bo")] }, {}],
    ["the stop after card 10", { index: 9, here: [firstCards(10)] }, {}],
    ["an earlier day", {}, { isToday: false }],
  ])("has none for %s", async (_who, more, props) => {
    await stepEnd(more as Partial<SavedGame>, props);
    expect(find("card")).toBeNull();
    expect(shown()).toBeNull();
    expect(calls()).toEqual([]);
  });
});
