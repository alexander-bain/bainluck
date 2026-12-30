/** @jest-environment jsdom */
/**
 * #16674: a signed-in player's own chance on a card, and of beating the person who sent them
 * a Showdown. The server works both out and words them. What these hold down on the website:
 *
 * - it shows the server's number and words as they came, and works nothing out;
 * - signed out, new to the game, or not read: the page is exactly what it was without it;
 * - it is one player's own, so never on a phone being passed around, and never another account's;
 * - one game is asked about once, and nothing to tap moves when the answer comes in late.
 *
 * Every player, card and number is made up.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/hooks", () => ({ usePageTracking: jest.fn(), useScrollDepth: jest.fn(), useEngagementTime: jest.fn() }));
jest.mock("@/lib/analytics/core", () => ({ trackEvent: jest.fn() }));

type Auth = { isAuthenticated: boolean; isLoading: boolean; isAuthAvailable: boolean; user: { uid: string } | null; getToken: () => Promise<string> };
const mockAuth: { current: Auth | null } = { current: null };
jest.mock("@/components/AuthProvider", () => ({ __esModule: true, useOptionalAuthContext: () => mockAuth.current }));

const mockDeck: { ids: (n: number) => string } = { ids: (n) => `srv-${n}` };
jest.mock("@/lib/guess/rodeoServed", () => ({
  useRodeoDeck: () => ({
    ready: true,
    cards: Array.from({ length: 24 }, (_, i) => ({
      id: mockDeck.ids(i + 1),
      topic: "Sports",
      prompt: `Made-up team ${i + 1} wins the made-up cup`,
      sub: "Made-up cup",
      answer: 40,
    })),
    readLabel: "Nov 15, 2025",
    served: true,
  }),
}));

import DailyGame from "@/app/guess/DailyGame";
import ShowdownPage from "@/app/guess/showdown/page";
import ShowdownLinkRound from "@/app/guess/showdown/r/[roundCode]/ShowdownLinkRound";
import StartPage from "@/app/guess/start/StartPageClient";
import { _resetPlayChancesForTest } from "@/hooks/usePlayChances";
import { fullGuess } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import {
  askAboutCards,
  askAboutDay,
  askAboutRound,
  type CardChance,
  chanceOfBeating,
  chanceOnCard,
  type PlayChances,
  readPlayChances,
} from "@/lib/guess/playChances";
import { pacificTodayPackId, saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import { buildShowdownSyncPayload } from "@/lib/guess/sync";
import type { GamePack } from "@/lib/guess/types";

const TODAY = pacificTodayPackId();
const DAY: GamePack = { ...GUESS_PACK, id: TODAY, code: "t1" };
const ROUND = "abcDEF123456";

const known = (id: string, percent: number, label = "Your chance of getting this right"): CardChance => ({
  card_id: id,
  player_hit_chance: percent,
  label,
  confidence_basis: { level: "topic", topic: "Sports", guesses: 14, text: "Based on your past Sports calls" },
});
const unknown = (id: string): CardChance => ({
  card_id: id,
  player_hit_chance: null,
  label: null,
  confidence_basis: { level: "none", topic: null, guesses: 2, text: null },
});
const answer = (cards: CardChance[], win: number | null = null): PlayChances => ({
  schema_version: "play-chances/v1",
  cards,
  win_probability_vs_opponent: win,
  win_basis: win === null ? null : "Based on how close you have both guessed before",
});
const someoneWhoPlays = answer(DAY.cards.map((card, i) => known(card.id, 60 + i)));
const someoneNew = answer(DAY.cards.map((card) => unknown(card.id)));

const signedIn = (uid: string): Auth => ({
  isAuthenticated: true,
  isLoading: false,
  isAuthAvailable: true,
  user: { uid },
  getToken: async () => `token-of-${uid}`,
});

let host: HTMLDivElement;
let root: Root | null;
let asks: { path: string; auth?: string }[];
/** What `/api/radar/chances` says. */
let says: (path: string) => Promise<unknown> | unknown;
let round: Record<string, unknown> | null;
const realFetch = global.fetch;
const ok = (body: unknown, status = 200) => ({ ok: status < 400, status, json: async () => body }) as Response;

beforeAll(() => {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
beforeEach(() => {
  window.localStorage.clear();
  _resetPlayChancesForTest();
  saveBetCheckAnswer("no");
  window.scrollTo = jest.fn();
  window.innerHeight = 844;
  mockAuth.current = signedIn("ann");
  mockDeck.ids = (n) => `srv-${n}`;
  asks = [];
  says = () => ok(someoneWhoPlays);
  round = null;
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
  global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), "http://localhost");
    if (url.pathname === "/api/radar/chances") {
      asks.push({ path: `${url.pathname}${url.search}`, auth: (init?.headers as Record<string, string>)?.Authorization });
      return says(url.search) as Promise<Response>;
    }
    if (url.pathname.startsWith("/api/guess/showdown/rounds/") && round) return ok(round);
    return ok({ entries: [] });
  }) as typeof fetch;
});
afterEach(async () => {
  await act(async () => root?.unmount());
  host.remove();
  global.fetch = realFetch;
});

const el = (id: string) => host.querySelector<HTMLElement>(`[data-testid="${id}"]`);
const words = (id: string) => el(id)?.textContent ?? null;
const settle = async () => {
  for (let i = 0; i < 8; i += 1) await act(async () => void (await Promise.resolve()));
};
const draw = async (page: React.ReactElement) => {
  await act(async () => root!.render(page));
  await settle();
};
const tap = async (id: string) => {
  await act(async () => el(id)!.click());
  await settle();
};
const YOURS = (percent: number) => `Your chance of getting this rightBased on your past Sports calls${percent}%`;

/** Taps the right answer to a tap card, locks it in and goes on. */
async function playCard(index: number) {
  await tap(`tap-${fullGuess(DAY.cards[index])}`);
  await tap("lock-button");
  await tap("next-button");
}

describe("what the page takes from the server", () => {
  test("only an answer it knows, and only a whole percent with its own words", () => {
    expect(readPlayChances(someoneWhoPlays)).toBe(someoneWhoPlays);
    for (const other of [null, "x", {}, { entries: [] }, { ...someoneWhoPlays, schema_version: "play-chances/v2" }, { schema_version: "play-chances/v1" }]) {
      expect(readPlayChances(other)).toBeNull();
    }
    expect(chanceOnCard(answer([known("a", 68)]), "a")).toEqual({
      percent: 68,
      label: "Your chance of getting this right",
      basis: "Based on your past Sports calls",
    });
    expect(chanceOnCard(answer([known("a", 68)]), "b")).toBeNull();
    expect(chanceOnCard(answer([unknown("a")]), "a")).toBeNull();
    expect(chanceOnCard(null, "a")).toBeNull();
    for (const wrong of [0.68, -1, 101, Number.NaN, "68"]) {
      expect(chanceOnCard(answer([known("a", wrong as number)]), "a")).toBeNull();
      expect(chanceOfBeating(answer([], wrong as number), "Sam")).toBeNull();
    }
    expect(chanceOfBeating(answer([], 54), "Sam")).toEqual({
      percent: 54,
      label: "Your chance of beating Sam",
      basis: "Based on how close you have both guessed before",
    });
    expect(chanceOfBeating(answer([]), "Sam")).toBeNull();
  });

  test("asks about one game, and not about cards the server never dealt", () => {
    expect(askAboutDay("2025-11-15")).toBe("day=2025-11-15");
    expect(askAboutDay("c1")).toBeNull();
    expect(askAboutRound("ab/c")).toBe("showdown=ab%2Fc");
    expect(askAboutCards(["srv-7", "r12", "srv-9"])).toBe("cards=srv-7,srv-9");
    expect(askAboutCards(["r1", "r2"])).toBeNull();
  });

  test("a saved round keeps the name the server finds the sender's game by", () => {
    // `SAVED_ROUND_PREFIX` in backend/app/services/play_chances_service.py. Change both or neither.
    const saved = buildShowdownSyncPayload([], [], [], ROUND, { dayPt: "2025-11-15", source: "live" });
    expect(saved.client_game_id).toBe(`web-showdown-${ROUND}`);
  });
});

describe("the Daily", () => {
  test("shows a signed-in player their own chance on each card, in the server's words, until it is answered", async () => {
    await draw(<DailyGame pack={DAY} />);
    await tap("start-button");
    expect(words("personal-hit-chance")).toBe(YOURS(60));
    await tap(`tap-${fullGuess(DAY.cards[0])}`);
    await tap("lock-button");
    expect(el("reveal")).not.toBeNull();
    expect(el("personal-hit-chance")).toBeNull();
    await tap("next-button");
    expect(words("personal-hit-chance")).toBe(YOURS(61));
    await playCard(1);
    expect(words("personal-hit-chance")).toBe(YOURS(62));
    expect(asks).toEqual([{ path: `/api/radar/chances?day=${TODAY}`, auth: "Bearer token-of-ann" }]);
  });

  test("somebody new, somebody signed out and a failed read all get the page without it", async () => {
    const card = async () => {
      await draw(<DailyGame key={Math.random()} pack={DAY} />);
      await tap(el("start-button") ? "start-button" : "carry-on");
      const html = el("card")!.outerHTML;
      window.localStorage.clear();
      saveBetCheckAnswer("no");
      _resetPlayChancesForTest();
      return html;
    };
    mockAuth.current = null;
    const signedOut = await card();
    expect(asks).toHaveLength(0);
    expect(signedOut).not.toContain("Your chance");

    mockAuth.current = signedIn("ann");
    for (const nothing of [
      () => ok(someoneNew),
      () => ok({ detail: "Not found" }, 404),
      () => ok({ detail: "Could not be read" }, 503),
      () => ok({ entries: [] }),
      () => Promise.reject(new Error("offline")),
    ]) {
      says = nothing;
      const before = asks.length;
      expect(await card()).toBe(signedOut);
      expect(asks.length).toBeGreaterThan(before);
    }
  });

  test("an answer that comes in while a card is up waits for the next card", async () => {
    let arrive: (r: Response) => void = () => {};
    says = () => new Promise<Response>((resolve) => (arrive = resolve));
    await draw(<DailyGame pack={DAY} />);
    await tap("start-button");
    const before = el("card")!.outerHTML;
    await act(async () => arrive(ok(someoneWhoPlays)));
    await settle();
    expect(el("card")!.outerHTML).toBe(before);
    await playCard(0);
    expect(words("personal-hit-chance")).toBe(YOURS(61));
  });

  test("on a short phone it is one line, so the answers stay above Lock in, and it stays that size while the card is up", async () => {
    const readOutOnly = () => el("personal-hit-chance")!.querySelector(".sr-only")?.textContent ?? null;
    window.innerHeight = 664;
    await draw(<DailyGame pack={DAY} />);
    await tap("start-button");
    expect(readOutOnly()).toBe("Based on your past Sports calls");
    window.innerHeight = 844;
    await tap(`tap-${fullGuess(DAY.cards[0])}`);
    expect(readOutOnly()).toBe("Based on your past Sports calls");
    await tap("lock-button");
    await tap("next-button");
    expect(words("personal-hit-chance")).toBe(YOURS(61));
    expect(readOutOnly()).toBeNull();
  });

  test("is never shown on a phone being passed around", async () => {
    await draw(<DailyGame pack={DAY} />);
    const name = el("name-input") as HTMLInputElement;
    const type = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
    for (const who of ["Bo", "Cy"]) {
      await act(async () => {
        type.call(name, who);
        name.dispatchEvent(new Event("input", { bubbles: true }));
      });
      await tap("add-name-button");
    }
    await tap("start-button");
    expect(el("pass-phone-notice")).not.toBeNull();
    expect(el("personal-hit-chance")).toBeNull();
  });

  test("the number is gone the moment they sign out, with the card still up", async () => {
    await draw(<DailyGame pack={DAY} />);
    await tap("start-button");
    expect(words("personal-hit-chance")).toBe(YOURS(60));
    mockAuth.current = { ...signedIn("ann"), isAuthenticated: false };
    await draw(<DailyGame pack={DAY} />);
    expect(el("card")).not.toBeNull();
    expect(el("personal-hit-chance")).toBeNull();
    expect(asks).toHaveLength(1);
  });

  test("one account is never shown another's number", async () => {
    await draw(<DailyGame pack={DAY} />);
    await tap("start-button");
    expect(words("personal-hit-chance")).toBe(YOURS(60));
    let arrive: (r: Response) => void = () => {};
    says = () => new Promise<Response>((resolve) => (arrive = resolve));
    mockAuth.current = signedIn("bob");
    await draw(<DailyGame pack={DAY} />);
    await tap("start-button");
    expect(el("card")).not.toBeNull();
    expect(el("personal-hit-chance")).toBeNull();
    expect(asks.map((a) => a.auth)).toEqual(["Bearer token-of-ann", "Bearer token-of-bob"]);
    await act(async () => arrive(ok(answer(DAY.cards.map((card) => known(card.id, 33))))));
    await playCard(0);
    expect(words("personal-hit-chance")).toBe(YOURS(33));
  });

  test("the start page asks first, so the first card has it, and the Daily does not ask again", async () => {
    await draw(<StartPage />);
    expect(asks.map((a) => a.path)).toEqual([`/api/radar/chances?day=${TODAY}`]);
    expect(host.textContent).not.toContain("Your chance");
    await draw(<DailyGame pack={DAY} autoStartFromDoor />);
    expect(words("personal-hit-chance")).toBe(YOURS(60));
    expect(asks).toHaveLength(1);
  });

  test("a read that failed is tried again on the next screen", async () => {
    says = () => ok({ detail: "Could not be read" }, 503);
    await draw(<StartPage />);
    says = () => ok(someoneWhoPlays);
    await draw(<DailyGame pack={DAY} autoStartFromDoor />);
    await playCard(0);
    expect(words("personal-hit-chance")).toBe(YOURS(61));
    expect(asks).toHaveLength(2);
  });

  test("once today's game is played there is nothing to ask", async () => {
    saveGame({ packId: TODAY, phase: "results", index: 14, turn: 0, here: [], link: [] });
    await draw(<StartPage />);
    expect(el("start-today")).not.toBeNull();
    expect(asks).toHaveLength(0);
  });

  test("a built-in set is nobody's day, so nothing is asked", async () => {
    await draw(<DailyGame pack={{ ...DAY, id: "c2" }} isLegacyPack />);
    await tap("start-button");
    expect(asks).toHaveLength(0);
  });
});

const WITHIN = "Your chance of landing within 10";
const dealt = (path: string) =>
  answer((new URLSearchParams(path).get("cards") ?? "").split(",").map((id, i) => known(id, 30 + i, WITHIN)));

describe("Showdown on one phone", () => {
  test("one player sees their own chance under the button, card by card", async () => {
    window.innerHeight = 664;
    says = (path) => ok(dealt(path));
    await draw(<ShowdownPage />);
    await tap("showdown-remove");
    await tap("showdown-start");
    expect(asks).toHaveLength(1);
    expect(asks[0].path).toMatch(/^\/api\/radar\/chances\?cards=srv-\d+(,srv-\d+){9}$/);
    expect(words("showdown-personal-hit-chance")).toBe(`${WITHIN}Based on your past Sports calls30%`);
    // After the last thing to tap, so it moves nothing when it comes in late.
    const under = el("showdown-show")!.compareDocumentPosition(el("showdown-personal-hit-chance")!);
    expect(under & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // There is room for both lines here, on a short phone too.
    expect(el("showdown-personal-hit-chance")!.querySelector(".sr-only")).toBeNull();
    await tap("showdown-show");
    expect(el("showdown-personal-hit-chance")).toBeNull();
    await tap("showdown-next");
    expect(words("showdown-personal-hit-chance")).toContain("31%");
    expect(asks).toHaveLength(1);
  });

  test.each([
    ["two players on one phone", 2, (n: number) => `srv-${n}`],
    ["the starter cards", 1, (n: number) => `r${n}`],
  ])("%s: nothing is asked and nothing is shown", async (_who, players, ids) => {
    mockDeck.ids = ids;
    await draw(<ShowdownPage />);
    if (players === 1) await tap("showdown-remove");
    await tap("showdown-start");
    expect(el("showdown-card")).not.toBeNull();
    expect(el("showdown-personal-hit-chance")).toBeNull();
    expect(asks).toHaveLength(0);
  });
});

describe("a Showdown somebody sent", () => {
  const CARDS = Array.from({ length: 10 }, (_, i) => ({
    id: `srv-${i + 1}`,
    card_id: i + 1,
    prompt: `Made-up route ${i + 1} finishes early`,
    sub: "Made-up race",
    topic: "Sports",
    emoji: "T",
  }));
  const open = {
    round_code: ROUND,
    share_path: `/guess/showdown/r/${ROUND}`,
    created_at: "2025-11-15T10:00:00Z",
    expires_at: "2025-11-22T10:00:00Z",
    seat_count: 1,
    seats_remaining: 5,
    cards: CARDS,
    seats: [{ seat_number: 1, nickname: "Sam", submitted_at: "2025-11-15T10:05:00Z" }],
  };
  const ten = CARDS.map((card, i) => known(card.id, 40 + i, WITHIN));
  const BEAT = "Your chance of beating SamBased on how close you have both guessed before54%";

  test("says the chance of beating the sender before card 1, in place of a board that starts level", async () => {
    round = open;
    says = () => ok(answer(ten, 54));
    await draw(<ShowdownLinkRound initialRoundCode={ROUND} />);
    expect(asks).toEqual([{ path: `/api/radar/chances?showdown=${ROUND}`, auth: "Bearer token-of-ann" }]);
    expect(words("showdown-win-chance")).toBe(BEAT);
    const under = el("showdown-link-start")!.compareDocumentPosition(el("showdown-win-chance")!);
    expect(under & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    await tap("showdown-link-start");
    expect(words("showdown-before-card-1")).toBe(`Before card 1${BEAT}`);
    expect(el("showdown-board")).toBeNull();
    expect(words("showdown-personal-hit-chance")).toBe(`${WITHIN}Based on your past Sports calls40%`);
    await tap("showdown-next-card");
    expect(el("showdown-win-chance")).toBeNull();
    expect(words("showdown-personal-hit-chance")).toContain("41%");
    expect(asks).toHaveLength(1);
  });

  const visit = async () => {
    await act(async () => root!.render(<p>Somewhere else on the site</p>));
    await draw(<ShowdownLinkRound initialRoundCode={ROUND} />);
  };
  const joined = (...names: string[]) => ({
    ...open,
    seat_count: names.length,
    seats_remaining: 6 - names.length,
    seats: names.map((nickname, i) => ({ seat_number: i + 1, nickname, submitted_at: "2025-11-15T10:05:00Z" })),
  });

  test("somebody else joins before a second visit: the chance against the first player is gone", async () => {
    round = open;
    says = () => ok(answer(ten, 54));
    await draw(<ShowdownLinkRound initialRoundCode={ROUND} />);
    expect(words("showdown-win-chance")).toBe(BEAT);
    round = joined("Sam", "Kit");
    says = () => ok(answer(ten));
    await visit();
    expect(words("showdown-link-inviter")).toContain("Sam and Kit already played");
    expect(el("showdown-win-chance")).toBeNull();
    await tap("showdown-link-start");
    expect(el("showdown-win-chance")).toBeNull();
    expect(el("showdown-board")).not.toBeNull();
    // Their own chance on the card does not depend on who else plays.
    expect(words("showdown-personal-hit-chance")).toContain("40%");
    expect(asks).toHaveLength(2);
  });

  test("the first player joins before a second visit: the chance against them is there", async () => {
    round = joined();
    says = () => ok(answer(ten));
    await draw(<ShowdownLinkRound initialRoundCode={ROUND} />);
    expect(el("showdown-win-chance")).toBeNull();
    round = open;
    says = () => ok(answer(ten, 54));
    await visit();
    expect(words("showdown-win-chance")).toBe(BEAT);
    await tap("showdown-link-start");
    expect(words("showdown-before-card-1")).toBe(`Before card 1${BEAT}`);
    expect(asks).toHaveLength(2);
  });

  test("a chance against one person is never shown beside two, whichever answer came first", async () => {
    round = joined("Sam", "Kit");
    says = () => ok(answer(ten, 54));
    await draw(<ShowdownLinkRound initialRoundCode={ROUND} />);
    expect(el("showdown-win-chance")).toBeNull();
    await tap("showdown-link-start");
    expect(el("showdown-win-chance")).toBeNull();
    expect(el("showdown-board")).not.toBeNull();
  });

  test("during one visit it is asked once and does not move, and a read left behind changes nothing", async () => {
    round = open;
    let fail: (e: Error) => void = () => {};
    says = () => new Promise((_, reject) => (fail = reject));
    await draw(<ShowdownLinkRound initialRoundCode={ROUND} />);
    says = () => ok(answer(ten, 54));
    await visit();
    await act(async () => fail(new Error("offline")));
    await settle();
    says = () => ok(answer(ten, 11));
    await tap("showdown-link-start");
    expect(words("showdown-before-card-1")).toBe(`Before card 1${BEAT}`);
    await tap("showdown-next-card");
    expect(words("showdown-personal-hit-chance")).toContain("41%");
    expect(asks).toHaveLength(2);
  });

  test("without a number for both, the page is the one everybody else gets", async () => {
    round = open;
    mockAuth.current = null;
    await draw(<ShowdownLinkRound initialRoundCode={ROUND} />);
    const setup = el("showdown-link-setup")!.outerHTML;
    await tap("showdown-link-start");
    const first = el("showdown-link-slot")!.outerHTML;
    expect(asks).toHaveLength(0);
    expect(el("showdown-board")).not.toBeNull();

    mockAuth.current = signedIn("ann");
    says = () => ok(answer(CARDS.map((card) => unknown(card.id))));
    await draw(<ShowdownLinkRound key="new" initialRoundCode={ROUND} />);
    expect(asks).toHaveLength(1);
    expect(el("showdown-link-setup")!.outerHTML).toBe(setup);
    await tap("showdown-link-start");
    expect(el("showdown-link-slot")!.outerHTML).toBe(first);
  });
});
