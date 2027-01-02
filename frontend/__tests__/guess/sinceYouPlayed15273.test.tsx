/**
 * @jest-environment jsdom
 *
 * #15273 — a player who comes back sees what happened to the cards they answered, and how the one
 * game they called went.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

let mockAuth: Record<string, unknown> | null = null;
jest.mock("@/components/AuthProvider", () => ({ useOptionalAuthContext: () => mockAuth }));
jest.mock("@/hooks", () => ({ usePageTracking: jest.fn(), useScrollDepth: jest.fn(), useEngagementTime: jest.fn() }));
jest.mock("@/lib/analytics/core", () => ({ trackEvent: jest.fn() }));
// A link's own `prefetch` leaves no mark on the page, so it is written on it here.
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ prefetch, ...props }: React.ComponentProps<"a"> & { prefetch?: boolean }) => <a {...props} data-prefetch={String(prefetch)} />,
}));

import ChanceGame from "@/app/guess/ChanceGame";
import SinceYouPlayed from "@/app/guess/SinceYouPlayed";
import StartPageClient from "@/app/guess/start/StartPageClient";
import { emptyEntry } from "@/lib/guess/engine";
import { LIVE_CALL_STORE, readLiveCalls, resetLiveCallsForTests, type LiveCall } from "@/lib/guess/liveCall";
import { fetchDayFollowUps, sinceYouPlayed, type LivePulseCard } from "@/lib/guess/livePulse";
import { GUESS_PACK } from "@/lib/guess/pack";
import { loadGame, saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";
import { lastDayAnswered } from "@/lib/guess/yesterday";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

// Noon in the Pacific.
const TODAY = "2024-07-15";
const YESTERDAY = "2024-07-14";
const NOW = `${TODAY}T19:00:00Z`;

const card = (number: number, more: Partial<LivePulseCard> = {}): LivePulseCard => ({
  card_id: `c${number}`,
  card_number: number,
  market_id: 9000 + number,
  outcome_name: "Yes",
  title: `Synthetic card ${number}`,
  status: "moved",
  frozen_percent: 40,
  frozen_display: "40%",
  now_percent: 52,
  now_display: "52%",
  delta_pp: 12,
  closes_at: null,
  href: `/futures/${9000 + number}`,
  ...more,
});
const settled = (number: number) =>
  card(number, { status: "settled", now_percent: 100, now_display: "100%", delta_pp: 60 });

/** A saved game with the first `count` cards answered, as the game itself writes it. */
function answered(day: string, count: number, more: Record<string, unknown> = {}, asOf?: string) {
  const guesses = Array.from({ length: 15 }, (_, i) => (i < count ? 1 : null));
  const game = { packId: day, phase: "play", index: count, here: [{ name: "You", guesses, asOf }], link: [], ...more };
  window.localStorage.setItem(`bainluck_guess_v1:${day}`, JSON.stringify(game));
}

const called = (more: Partial<LiveCall> = {}): LiveCall => ({
  event_id: 77,
  side: "home",
  name: "Harbor Gulls",
  other: "Cedar Foxes",
  percent_display: "61%",
  starts_at: `${YESTERDAY}T23:30:00.000Z`,
  day: YESTERDAY,
  called_at: `${YESTERDAY}T19:00:00.000Z`,
  ...more,
});
const keepCalls = (...calls: LiveCall[]) =>
  window.localStorage.setItem(LIVE_CALL_STORE, JSON.stringify({ v: 1, calls }));

interface Served {
  cards?: unknown;
  /** Which set of that day's cards they are. */
  asOf?: unknown;
  /** How every called game stands, or a game's own answer by its number. */
  call?: Record<string, unknown> | null;
  calls?: Record<string, Record<string, unknown>>;
}
/** The server always names both teams. They are on the sides they had when called, unless a test moves them. */
function teamsCalled(id: number) {
  const call = readLiveCalls().find((one) => one.event_id === id);
  const team = (name?: string) => (name ? { name, percent: null, display: null } : null);
  return call?.side === "away" ? { home: team(call.other), away: team(call.name) } : { home: team(call?.name), away: team(call?.other) };
}
const asked: string[] = [];
function serve({ cards, asOf, call: everyCall, calls }: Served) {
  asked.length = 0;
  globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    asked.push(url.replace(/^.*\/api/, "/api"));
    if (url.includes("/live-pulse")) return reply({ day: YESTERDAY, as_of: asOf, items: [], ...(cards === undefined ? {} : { cards }) });
    const id = /live-calls\/(\d+)$/.exec(url)?.[1];
    const call = (id && calls?.[id]) || everyCall;
    if (id) return call ? reply({ event_id: Number(id), starts_at: null, ...teamsCalled(Number(id)), winner: null, ...call }) : reply({}, 503);
    return reply({ entries: [], items: [], total_count: 0 });
  }) as unknown as typeof fetch;
}
const reply = (body: unknown, status = 200) => ({ ok: status === 200, status, json: async () => body, text: async () => JSON.stringify(body) });

const origFetch = globalThis.fetch;
let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  jest.useFakeTimers({
    now: new Date(NOW),
    doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "queueMicrotask"],
  });
  window.localStorage.clear();
  window.sessionStorage.clear();
  resetLiveCallsForTests();
  mockAuth = null;
  window.scrollTo = jest.fn();
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  globalThis.fetch = origFetch;
  jest.useRealTimers();
});

async function show(node: React.ReactNode) {
  await act(async () => root.render(node));
  for (let i = 0; i < 10; i += 1) await act(async () => Promise.resolve());
}
const find = (id: string) => host.querySelector<HTMLElement>(`[data-testid="${id}"]`);
const text = (id: string) => find(id)?.textContent ?? null;
/** A fresh page on the same browser, at noon in the Pacific on `day`. */
async function visit(day: string, node: React.ReactNode = <SinceYouPlayed />) {
  await act(async () => root.unmount());
  root = createRoot(host);
  jest.setSystemTime(new Date(`${day}T19:00:00Z`));
  asked.length = 0;
  await show(node);
}
const told = () => Array.from(host.querySelectorAll('[data-testid="since-you-played-call"] > span:first-child'), (one) => one.textContent);

describe("every card that changed, from the same address as the three", () => {
  it("reads the cards with their numbers, and leaves out what it can't place", async () => {
    serve({ cards: [card(1), card(15), card(0), card(16), card(2, { card_number: 2.5 }), { ...card(3), card_number: "3" }, { ...card(4), title: "" }, null] });
    expect((await fetchDayFollowUps(YESTERDAY))?.map((one) => one.card_number)).toEqual([1, 15]);
    expect(asked).toEqual([`/api/guess/daily/${YESTERDAY}/live-pulse`]);
    expect((globalThis.fetch as jest.Mock).mock.calls[0][1]).toMatchObject({ method: "GET", credentials: "omit" });
  });

  it("is null for a server that sends no cards yet, and when it can't be read", async () => {
    serve({});
    expect(await fetchDayFollowUps(YESTERDAY)).toBeNull();
    serve({ cards: [] });
    expect(await fetchDayFollowUps(YESTERDAY)).toEqual([]);
    expect(await fetchDayFollowUps("yesterday")).toBeNull();
    globalThis.fetch = jest.fn(async () => reply({ cards: [card(1)] }, 503)) as unknown as typeof fetch;
    expect(await fetchDayFollowUps(YESTERDAY)).toBeNull();
  });

  it("is null for another set of that day's cards than the one answered here", async () => {
    const ask = async (served: unknown, asOf?: string | null) => {
      serve({ cards: [card(1)], asOf: served });
      return (await fetchDayFollowUps(YESTERDAY, { asOf }))?.length ?? null;
    };
    expect(await ask("Sun Jul 14, 9:10 AM PT", "Sun Jul 14, 12:05 AM PT")).toBeNull();
    expect(await ask("Sun Jul 14, 12:05 AM PT", "Sun Jul 14, 12:05 AM PT")).toBe(1);
    // Where either is not known, nothing says that they differ.
    expect(await ask("Sun Jul 14, 9:10 AM PT", null)).toBe(1);
    expect(await ask(undefined, "Sun Jul 14, 12:05 AM PT")).toBe(1);
  });
});

describe("what happened to the cards answered here", () => {
  it("counts only answered cards, and only results and moves of five points or more", () => {
    const cards = [settled(1), card(2, { delta_pp: -5 }), card(3, { delta_pp: 4 }), card(4, { status: "closing_soon", delta_pp: 0 }), settled(9)];
    expect(sinceYouPlayed(cards, [1, 2, 3, 4, 5])).toMatchObject({ settled: 1, movedBig: 1 });
    expect(sinceYouPlayed(cards, [3, 4, 5])).toBeNull();
    expect(sinceYouPlayed(cards, [])).toBeNull();
    // A card that closes soon and has moved a long way has still moved.
    expect(sinceYouPlayed([card(4, { status: "closing_soon", delta_pp: 9 })], [4])).toMatchObject({ settled: 0, movedBig: 1 });
  });

  it("shows three: results first, then the biggest moves either way", () => {
    const cards = [card(2, { delta_pp: 6 }), card(3, { delta_pp: -30 }), card(5, { delta_pp: 12 }), settled(4)];
    const told = sinceYouPlayed(cards, [1, 2, 3, 4, 5]);
    expect(told?.rows.map((one) => one.card_number)).toEqual([4, 3, 5]);
    expect(told).toMatchObject({ settled: 1, movedBig: 3 });
  });
});

describe("the last earlier day answered here", () => {
  it("looks from yesterday back two weeks, and never at today", () => {
    answered(TODAY, 15);
    expect(lastDayAnswered(TODAY)).toBeNull();
    answered("2024-07-01", 2);
    expect(lastDayAnswered(TODAY)).toEqual({ day: "2024-07-01", cardNumbers: [1, 2], asOf: null });
    expect(lastDayAnswered("2024-07-16")).toEqual({ day: TODAY, cardNumbers: expect.any(Array), asOf: null });
    answered(YESTERDAY, 5, {}, "Sun Jul 14, 12:05 AM PT");
    expect(lastDayAnswered(TODAY)).toEqual({ day: YESTERDAY, cardNumbers: [1, 2, 3, 4, 5], asOf: "Sun Jul 14, 12:05 AM PT" });
    window.localStorage.clear();
    answered("2024-06-30", 5);
    expect(lastDayAnswered(TODAY)).toBeNull();
  });

  it("passes over a day whose cards were changed after the answers, and one with no answer", () => {
    answered("2024-07-12", 5);
    answered("2024-07-13", 0);
    answered(YESTERDAY, 5, { packChanged: true });
    expect(lastDayAnswered(TODAY)?.day).toBe("2024-07-12");
    window.localStorage.setItem(`bainluck_guess_v1:${YESTERDAY}`, "{");
    expect(lastDayAnswered(TODAY)?.day).toBe("2024-07-12");
  });
});

describe("on the page", () => {
  it("says how many settled and moved big, and shows the server's own numbers", async () => {
    answered(YESTERDAY, 15);
    serve({ cards: [settled(1), settled(7), card(3, { now_display: ">99%", now_percent: 99, delta_pp: 59 }), card(4), card(5, { delta_pp: -8 })] });
    await show(<SinceYouPlayed />);
    expect(find("since-you-played")?.querySelector("h2")?.textContent).toBe("Since you played: 2 settled · 3 moved big");
    expect(text("since-you-played-note")).toBe("From the cards you answered yesterday. Big means 5 points or more.");
    const rows = find("since-you-played-cards")!.querySelectorAll("li");
    expect(Array.from(rows, (row) => row.querySelector("p")?.textContent)).toEqual(["Synthetic card 1", "Synthetic card 7", "Synthetic card 3"]);
    expect(text("live-pulse-move-9003")).toBe("Then 40%→Now >99%");
    expect(find("since-you-played-call")).toBeNull();
    // No call, so no game is asked about.
    expect(asked).toEqual([`/api/guess/daily/${YESTERDAY}/live-pulse`]);
  });

  it("prints a settled card's chance then and its result as the server wrote them", async () => {
    answered(YESTERDAY, 5);
    serve({
      cards: [
        card(1, { status: "settled", frozen_percent: 1, frozen_display: "<1%", now_percent: 100, now_display: "100%", delta_pp: 99 }),
        card(2, { status: "settled", frozen_percent: 84, frozen_display: "84%", now_percent: 0, now_display: "0%", delta_pp: -84 }),
      ],
    });
    await show(<SinceYouPlayed />);
    expect(find("since-you-played")?.querySelector("h2")?.textContent).toBe("Since you played: 2 settled");
    expect(text("live-pulse-move-9001")).toBe("Then <1%→Final 100%");
    expect(text("live-pulse-move-9002")).toBe("Then 84%→Final 0%");
  });

  it("names an older day, and leaves out a part that is zero", async () => {
    answered("2024-07-10", 5);
    serve({ cards: [settled(1)] });
    await show(<SinceYouPlayed />);
    expect(find("since-you-played")?.querySelector("h2")?.textContent).toBe("Since you played: 1 settled");
    expect(text("since-you-played-note")).toBe("From the cards you answered on Jul 10.");
  });

  it.each([
    [{ status: "settled", winner: "home" }, "You called Harbor Gulls. They won."],
    [{ status: "settled", winner: "away" }, "You called Harbor Gulls. Cedar Foxes won."],
    [{ status: "settled", winner: "draw" }, "You called Harbor Gulls. It ended in a draw."],
    [{ status: "live", home: { name: "Harbor Gulls", percent: 64, display: "64%" } }, "You called Harbor Gulls. Now 64%."],
    [{ status: "scheduled", starts_at: `${TODAY}T23:30:00Z` }, "You called Harbor Gulls. Starts 11:30\u00a0PM\u00a0UTC."],
  ])("tells how their call stands: %o", async (call, words) => {
    keepCalls(called());
    serve({ call });
    await show(<SinceYouPlayed />);
    expect(text("since-you-played-call")).toBe(`${words}Cedar Foxes vs Harbor Gulls. 61% when you called it.`);
    expect(find("since-you-played")?.querySelector("h2")?.textContent).toBe("Your live call");
    expect(find("since-you-played-call")?.getAttribute("href")).toBe("/events/77");
    // The address names the game and not the side.
    expect(asked).toEqual(["/api/guess/daily/live-calls/77"]);
  });

  it("gives the chance of the team they called when that is the visiting one", async () => {
    keepCalls(called({ side: "away", name: "Cedar Foxes", other: "Harbor Gulls", percent_display: "39%" }));
    serve({ call: { status: "live", home: { name: "Harbor Gulls", percent: 64, display: "64%" }, away: { name: "Cedar Foxes", percent: 36, display: "36%" } } });
    await show(<SinceYouPlayed />);
    expect(text("since-you-played-call")).toBe("You called Cedar Foxes. Now 36%.Cedar Foxes vs Harbor Gulls. 39% when you called it.");
  });

  // The same game, after a better schedule said that Cedar Foxes were at home all along.
  const SWAPPED = {
    home: { name: "Cedar Foxes", percent: 72, display: "72%" },
    away: { name: "Harbor Gulls", percent: 28, display: "28%" },
  };
  it.each([
    [{ status: "live" }, "You called Harbor Gulls. Now 28%."],
    [{ status: "settled", winner: "home" }, "You called Harbor Gulls. Cedar Foxes won."],
    [{ status: "settled", winner: "away" }, "You called Harbor Gulls. They won."],
  ])("follows their team when home and away were corrected after the call: %o", async (call, words) => {
    keepCalls(called());
    serve({ call: { ...SWAPPED, ...call } });
    await show(<SinceYouPlayed />);
    expect(text("since-you-played-call")).toBe(`${words}Harbor Gulls vs Cedar Foxes. 61% when you called it.`);
  });

  it("says nothing of a game whose teams are not the two they chose between, and tells it once they are", async () => {
    keepCalls(called());
    for (const status of ["live", "settled"]) {
      serve({ call: { status, winner: status === "settled" ? "home" : null, away: { name: "Oak Hens", percent: 28, display: "28%" } } });
      await show(<SinceYouPlayed key={status} />);
      expect(host.innerHTML).toBe("");
    }
    expect(readLiveCalls()[0]).not.toHaveProperty("told");
    serve({ call: { ...SWAPPED, status: "settled", winner: "home" } });
    await visit("2024-07-16");
    expect(told()).toEqual(["You called Harbor Gulls. Cedar Foxes won."]);
    expect(readLiveCalls()[0].told).toBe("2024-07-16");
  });

  it("tells every call they have not been told about, and asks for them at once", async () => {
    // One game was called the day before it was played, and another on the day itself.
    answered(YESTERDAY, 5);
    keepCalls(
      called({ event_id: 78, name: "Oak Hens", other: "Salt Larks" }),
      called({ day: "2024-07-13", called_at: "2024-07-13T19:00:00.000Z" }),
    );
    serve({ cards: [], calls: { 78: { status: "settled", winner: "home" }, 77: { status: "settled", winner: "away" } } });
    const answer = globalThis.fetch;
    let release = () => {};
    const gate = new Promise<void>((done) => (release = done));
    globalThis.fetch = jest.fn(async (...args: Parameters<typeof fetch>) => {
      const reply = await answer(...args);
      await gate;
      return reply;
    }) as unknown as typeof fetch;
    await show(<SinceYouPlayed />);
    // The second is not kept waiting for the first.
    expect(asked.filter((url) => url.includes("live-calls"))).toEqual(["/api/guess/daily/live-calls/78", "/api/guess/daily/live-calls/77"]);
    await act(async () => release());
    for (let i = 0; i < 10; i += 1) await act(async () => Promise.resolve());
    expect(told()).toEqual(["You called Oak Hens. They won.", "You called Harbor Gulls. Cedar Foxes won."]);
    expect(find("since-you-played")?.querySelector("h2")?.textContent).toBe("Your live calls");
  });

  it("tells three calls at most, and passes over one that nobody can grade", async () => {
    const days = ["2024-07-14", "2024-07-13", "2024-07-12", "2024-07-11", "2024-07-10"];
    keepCalls(...days.map((day, i) => called({ event_id: 80 + i, name: `Team ${i}`, day, starts_at: `${day}T23:30:00.000Z`, called_at: `${day}T19:00:00.000Z` })));
    serve({ call: { status: "settled", winner: "home" }, calls: { 81: { status: "unknown" } } });
    await show(<SinceYouPlayed />);
    expect(told()).toEqual(["You called Team 0. They won.", "You called Team 2. They won.", "You called Team 3. They won."]);
    // The fourth result was read and left out, so nobody has been told it yet.
    await visit("2024-07-16");
    expect(told()).toEqual(["You called Team 4. They won."]);
  });

  it("says nothing of a call that nobody can grade", async () => {
    keepCalls(called());
    for (const call of [{ status: "unknown" }, null]) {
      serve({ call });
      await show(<SinceYouPlayed key={String(call)} />);
      expect(host.innerHTML).toBe("");
    }
  });

  it("tells today's own call only once it is settled, before the earlier one", async () => {
    keepCalls(
      called({ event_id: 78, name: "Oak Hens", day: TODAY, starts_at: `${TODAY}T18:00:00.000Z`, called_at: `${TODAY}T17:00:00.000Z` }),
      called(),
    );
    serve({ call: { status: "live" } });
    await show(<SinceYouPlayed />);
    expect(told()).toEqual(["You called Harbor Gulls. The game is on."]);
    expect(asked).toEqual(["/api/guess/daily/live-calls/78", "/api/guess/daily/live-calls/77"]);
    serve({ call: { status: "settled", winner: "home" } });
    await show(<SinceYouPlayed key="later" />);
    expect(told()).toEqual(["You called Oak Hens. They won.", "You called Harbor Gulls. They won."]);
  });

  it("is not there while it loads, on an error, or for someone who has never played", async () => {
    serve({ cards: [settled(1)] });
    await show(<SinceYouPlayed />);
    expect(asked).toEqual([]);
    answered(YESTERDAY, 5);
    let finish: (value: unknown) => void = () => {};
    globalThis.fetch = jest.fn(() => new Promise((resolve) => (finish = resolve))) as unknown as typeof fetch;
    await show(<SinceYouPlayed key="slow" />);
    expect(host.innerHTML).toBe("");
    await act(async () => finish(reply({}, 503)));
    expect(host.innerHTML).toBe("");
  });

  it("takes no late answer to what it no longer asks for", async () => {
    answered(YESTERDAY, 5);
    let finish: (value: unknown) => void = () => {};
    globalThis.fetch = jest.fn(() => new Promise((resolve) => (finish = resolve))) as unknown as typeof fetch;
    await show(<SinceYouPlayed />);
    await show(<SinceYouPlayed callOnly />);
    await act(async () => finish(reply({ cards: [settled(1)] })));
    for (let i = 0; i < 10; i += 1) await act(async () => Promise.resolve());
    expect(host.innerHTML).toBe("");
  });

  it("leaves the cards out for a signed-in player, whose account lists them on the same page", async () => {
    answered(YESTERDAY, 5);
    keepCalls(called());
    serve({ cards: [settled(1)], call: { status: "settled", winner: "home" } });
    await show(<SinceYouPlayed callOnly />);
    expect(text("since-you-played-call")).toContain("They won.");
    expect(find("since-you-played-cards")).toBeNull();
    expect(asked).toEqual(["/api/guess/daily/live-calls/77"]);
  });
});

describe("a call is told until its result has really been told", () => {
  const WON = { status: "settled", winner: "home" };

  it("is not told by a result that is further down the page than they scrolled", async () => {
    const watched = new Map<Element, () => void>();
    class Watcher {
      constructor(private onChange: (entries: { isIntersecting: boolean }[]) => void) {}
      observe(el: Element) {
        this.onChange([{ isIntersecting: false }]);
        watched.set(el, () => this.onChange([{ isIntersecting: true }]));
      }
      disconnect() {}
    }
    Object.assign(globalThis, { IntersectionObserver: Watcher });
    try {
      keepCalls(called());
      serve({ cards: [], call: WON });
      await visit(TODAY);
      expect(told()).toEqual(["You called Harbor Gulls. They won."]);
      expect(readLiveCalls()[0]).not.toHaveProperty("told");
      await visit("2024-07-16");
      expect(told()).toEqual(["You called Harbor Gulls. They won."]);
      watched.get(find("since-you-played-call")!.firstElementChild!)!();
      expect(readLiveCalls()[0].told).toBe("2024-07-16");
      await visit("2024-07-17");
      expect(told()).toEqual([]);
    } finally {
      delete (globalThis as { IntersectionObserver?: unknown }).IntersectionObserver;
    }
  });

  it("waits for a player who came in by another door and played the day after", async () => {
    keepCalls(called({ day: "2024-07-13", starts_at: "2024-07-14T02:00:00.000Z", called_at: "2024-07-13T19:00:00.000Z" }));
    // The day after the game was played to the end, and the call was on no screen on the way.
    answered(YESTERDAY, 15, { phase: "results" });
    serve({ cards: [], call: WON });
    for (const hour of ["first visit", "later that day"]) {
      await visit(TODAY, <StartPageClient key={hour} />);
      expect(told()).toEqual(["You called Harbor Gulls. They won."]);
    }
    expect(readLiveCalls()[0].told).toBe(TODAY);
    await visit("2024-07-16", <StartPageClient />);
    expect(told()).toEqual([]);
    expect(asked.filter((url) => url.includes("live-calls"))).toEqual([]);
  });

  it.each([
    ["could not be read", null, null],
    ["could not be graded", { status: "unknown" }, null],
    ["was still on", { status: "live", home: { name: "Harbor Gulls", percent: 64, display: "64%" } }, "You called Harbor Gulls. Now 64%."],
    ["had been put off", { status: "scheduled", starts_at: "2024-07-16T23:30:00Z" }, "You called Harbor Gulls. Starts tomorrow 11:30\u00a0PM\u00a0UTC."],
  ])("still tells the result of a game that %s at the first look", async (_why, first, words) => {
    keepCalls(called());
    serve({ cards: [], call: first });
    await visit(TODAY);
    expect(told()).toEqual(words ? [words] : []);
    expect(readLiveCalls()[0]).not.toHaveProperty("told");
    answered(TODAY, 15, { phase: "results" });
    for (const day of ["2024-07-16", "2024-07-17"]) {
      serve({ cards: [], call: first });
      await visit(day);
      answered(day, 15, { phase: "results" });
    }
    serve({ cards: [], call: WON });
    await visit("2024-07-18");
    expect(told()).toEqual(["You called Harbor Gulls. They won."]);
    await visit("2024-07-19");
    expect(told()).toEqual([]);
  });
});

it("asks for no page it links to before a tap", async () => {
  answered(YESTERDAY, 5);
  keepCalls(called());
  serve({ cards: [settled(1), card(2, { href: "/events/78" })], call: { status: "settled", winner: "home" } });
  await show(<SinceYouPlayed />);
  const links = Array.from(find("since-you-played")!.querySelectorAll("a"), (link) => [link.getAttribute("href"), link.dataset.prefetch]);
  expect(links).toEqual([["/events/77", "false"], ["/futures/9001", "false"], ["/events/78", "false"]]);
});

it("lets the counts in the heading break when the text is large", async () => {
  answered(YESTERDAY, 5);
  serve({ cards: [settled(1)] });
  await show(<SinceYouPlayed />);
  expect(find("since-you-played")!.querySelector("h2 span")!.className).toBe("inline-block");
});

it("keeps room for a card's name with large text, where the badge goes under it", async () => {
  answered(YESTERDAY, 5);
  serve({ cards: [settled(1)] });
  await show(<SinceYouPlayed />);
  const name = find("since-you-played")!.querySelector("li p")!;
  expect(name.className).toContain("min-w-[9rem]");
  expect(name.parentElement!.className).toContain("flex-wrap");
});

describe("a day whose cards were replaced after they were answered", () => {
  const old: GamePack = { ...GUESS_PACK, id: YESTERDAY, code: "fx1", asOf: "Sun Jul 14, 12:05 AM PT" };
  const ENTRY = { ...emptyEntry(old, "You", "here"), guesses: old.cards.map((_, i) => (i < 5 ? 0 : null)) };

  it("is kept with the game that is played, and stays when that game is opened on the new cards", async () => {
    jest.setSystemTime(new Date(`${YESTERDAY}T19:00:00Z`));
    serve({});
    await show(<ChanceGame pack={old} isToday />);
    await act(async () => find("start-button")!.click());
    expect(loadGame(old)?.here[0].asOf).toBe(old.asOf);
    saveGame({ packId: YESTERDAY, phase: "play", index: 5, turn: 0, here: [ENTRY], link: [] });
    expect(loadGame({ ...old, asOf: "Sun Jul 14, 9:10 AM PT" })?.here[0].asOf).toBe(old.asOf);
  });

  it("is the new day's cards for a game that was opened before they changed and not answered yet", async () => {
    saveGame({ packId: YESTERDAY, phase: "play", index: 0, turn: 0, here: [emptyEntry(old, "You", "here")], link: [] });
    expect(loadGame({ ...old, asOf: "Sun Jul 14, 9:10 AM PT" })?.here[0].asOf).toBe("Sun Jul 14, 9:10 AM PT");
  });

  it("says nothing of the new cards, which this player never saw", async () => {
    saveGame({ packId: YESTERDAY, phase: "round", index: 4, turn: 0, here: [ENTRY], link: [] });
    serve({ cards: [settled(1)], asOf: "Sun Jul 14, 9:10 AM PT" });
    await visit(TODAY);
    expect(asked).toEqual([`/api/guess/daily/${YESTERDAY}/live-pulse`]);
    expect(host.innerHTML).toBe("");
    serve({ cards: [settled(1)], asOf: old.asOf });
    await visit(TODAY);
    expect(find("since-you-played")?.querySelector("h2")?.textContent).toBe("Since you played: 1 settled");
  });
});

describe("where a returning player finds it", () => {
  const follows = (first: string, then: string) =>
    Boolean(find(first)!.compareDocumentPosition(find(then)!) & Node.DOCUMENT_POSITION_FOLLOWING);
  /** What is on the page before the answer comes, and where the new section is once it has. */
  async function slowly(node: React.ReactNode) {
    const answer = globalThis.fetch;
    let release = () => {};
    const gate = new Promise<void>((done) => (release = done));
    globalThis.fetch = jest.fn(async (...args: Parameters<typeof fetch>) => {
      if (/live-pulse|live-calls/.test(String(args[0]))) await gate;
      return answer(...args);
    }) as unknown as typeof fetch;
    await show(node);
    expect(find("since-you-played")).toBeNull();
    const before = Array.from(host.querySelectorAll<HTMLElement>("[data-testid]"), (one) => one.dataset.testid!);
    await act(async () => release());
    for (let i = 0; i < 10; i += 1) await act(async () => Promise.resolve());
    expect(find("since-you-played")).not.toBeNull();
    return before;
  }

  it("is under everything that the start page already shows, so nothing moves", async () => {
    answered(YESTERDAY, 15, { phase: "results" });
    answered(TODAY, 15, { phase: "results" });
    serve({ cards: [settled(1)] });
    mockAuth = { isLoading: false, isAuthenticated: false, isAuthAvailable: true };
    const before = await slowly(<StartPageClient />);
    expect(before).toEqual(expect.arrayContaining(["start-today", "start-more-ways", "start-free-note", "start-existing-account", "start-way-together"]));
    expect(before.filter((id) => !follows(id, "since-you-played"))).toEqual([]);
  });

  it("waits to know who is signed in, and then shows them one list and not two", async () => {
    answered(YESTERDAY, 5);
    serve({ cards: [settled(1)] });
    mockAuth = { isLoading: true, isAuthenticated: false };
    await show(<StartPageClient />);
    expect(asked.filter((url) => url.includes("live-pulse"))).toEqual([]);
    mockAuth = { isLoading: false, isAuthenticated: true, getToken: async () => null };
    await show(<StartPageClient />);
    expect(asked.filter((url) => url.includes("live-pulse"))).toEqual([]);
    expect(find("since-you-played")).toBeNull();
  });

  it("is under the game's own first buttons and the day's board, and not with an old set", async () => {
    const pack: GamePack = { ...GUESS_PACK, id: TODAY, code: "fx1", cards: GUESS_PACK.cards.map((one, i) => ({ ...one, prompt: `Synthetic card ${i + 1}` })) };
    answered(YESTERDAY, 5);
    answered(TODAY, 2);
    serve({ cards: [settled(1)] });
    const before = await slowly(<ChanceGame pack={pack} isToday />);
    expect(before).toEqual(expect.arrayContaining(["carry-on", "start-over", "home-send-game", "start-board-toggle"]));
    for (const button of host.querySelectorAll<HTMLElement>("button")) expect(follows(button.dataset.testid!, "since-you-played")).toBe(true);
    await act(async () => root.unmount());
    root = createRoot(host);
    await show(<ChanceGame pack={{ ...pack, id: "legacy-set" }} isToday={false} isLegacyPack />);
    expect(find("start-panel")).not.toBeNull();
    expect(find("since-you-played")).toBeNull();
  });
});
