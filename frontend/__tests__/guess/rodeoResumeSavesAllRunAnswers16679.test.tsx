/** @jest-environment jsdom */
/**
 * #16679: a signed-in Rodeo run reloaded mid-run must still send every answer
 * in the current run (not only the cards played after the reload), never
 * include plays from an earlier finished run, and preserve each card's real
 * market from #16678.
 *
 * Every card, market, user and date here is made up (historical date literals
 * only, so wallClockDatedFixtures14091 passes).
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: jest.fn(),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

const MOCK_USER = { uid: "made-up-rodeo-user-16679" };
const mockGetToken = jest.fn(async () => "made-up-token");
const MOCK_AUTH = {
  user: MOCK_USER,
  isLoading: false,
  isAuthenticated: true,
  isAuthAvailable: true,
  authError: null,
  signInWithGoogle: jest.fn(),
  signInWithApple: jest.fn(),
  signOut: jest.fn(),
  getToken: mockGetToken,
};

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => MOCK_AUTH,
}));

import RodeoPage from "@/app/guess/rodeo/page";
import { currentRunPlays, type RodeoPlay } from "@/lib/guess/rodeo";
import { loadRodeo } from "@/lib/guess/rodeoStorage";
import type { GuessUserGameSavePayload } from "@/lib/guess/sync";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

interface ServedFixtureCard {
  id: string;
  topic: "Sports" | "Screen and music" | "Space and tech" | "World and money";
  prompt: string;
  sub: string;
  answer: number;
  market_id: number;
}

const FIXTURE_CARDS: ServedFixtureCard[] = Array.from({ length: 20 }, (_, i) => ({
  id: `srv-${4501 + i}`,
  topic: (["Sports", "Screen and music", "Space and tech", "World and money"] as const)[i % 4],
  prompt: `Made-up club ${i + 1} reaches the made-up semifinal`,
  sub: `Made-up league ${i + 1}`,
  // Safe when guessing 50% (within 20 of 50); we set slider to 95% (miss: 45) to end a run.
  answer: 50,
  market_id: 80001 + i,
}));

function expectedMarketIdForCardId(cardId: string): number {
  const found = FIXTURE_CARDS.find((c) => c.id === cardId);
  if (!found) throw new Error(`Unknown fixture card ${cardId}`);
  return found.market_id;
}

async function flushUi(rounds = 8): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

function setSliderValue(host: HTMLDivElement, value: number): void {
  const input = host.querySelector<HTMLInputElement>('[data-testid="rodeo-slider"]');
  if (!input) throw new Error("Missing rodeo slider");
  const nativeSetter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
  nativeSetter?.call(input, String(value));
  input.dispatchEvent(new Event("input", { bubbles: true }));
  input.dispatchEvent(new Event("change", { bubbles: true }));
}

function currentCardIdByPrompt(host: HTMLDivElement): string {
  const prompt = host.querySelector('[data-testid="rodeo-card"] h2')?.textContent?.trim();
  const found = FIXTURE_CARDS.find((c) => c.prompt === prompt);
  if (!found) throw new Error(`Unrecognized card prompt: ${prompt}`);
  return found.id;
}

async function lockSafe(host: HTMLDivElement): Promise<string> {
  const cardId = currentCardIdByPrompt(host);
  await act(async () => {
    setSliderValue(host, 50);
  });
  await act(async () => {
    host.querySelector<HTMLButtonElement>('[data-testid="rodeo-lock"]')!.click();
  });
  await flushUi();
  expect(host.querySelector('[data-testid="rodeo-verdict"]')?.textContent).toContain("Safe.");
  return cardId;
}

async function lockMiss(host: HTMLDivElement): Promise<string> {
  const cardId = currentCardIdByPrompt(host);
  await act(async () => {
    setSliderValue(host, 95);
  });
  await act(async () => {
    host.querySelector<HTMLButtonElement>('[data-testid="rodeo-lock"]')!.click();
  });
  await flushUi();
  expect(host.querySelector('[data-testid="rodeo-verdict"]')?.textContent).toContain("run ends");
  return cardId;
}

async function clickNext(host: HTMLDivElement): Promise<void> {
  await act(async () => {
    host.querySelector<HTMLButtonElement>('[data-testid="rodeo-next"]')!.click();
  });
  await flushUi();
}

describe("#16679 — signed-in Rodeo reload preserves current run answers", () => {
  const origFetch = globalThis.fetch;
  let host: HTMLDivElement;
  let root: Root | null = null;
  let savedGames: GuessUserGameSavePayload[];

  async function mountPage(): Promise<void> {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
    }
    host.remove();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
    await act(async () => {
      root?.render(<RodeoPage />);
    });
    await flushUi(10);
  }

  beforeEach(() => {
    window.localStorage.clear();
    savedGames = [];
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
    jest.spyOn(window, "scrollTo").mockImplementation(() => {});
    jest.spyOn(Math, "random").mockReturnValue(0.42);
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes("/api/guess/me/games") && (init?.method ?? "GET").toUpperCase() === "POST") {
        const body = JSON.parse(String(init?.body)) as GuessUserGameSavePayload;
        savedGames.push(body);
        return {
          ok: true,
          status: 200,
          json: async () => ({ status: "saved", game: { id: savedGames.length, ...body } }),
        } as Response;
      }
      if (url.includes("/api/guess/rodeo")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            cards: FIXTURE_CARDS,
            read_at: "2025-01-07T12:00:00Z",
          }),
        } as Response;
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({}),
      } as Response;
    }) as typeof fetch;
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host.remove();
    globalThis.fetch = origFetch;
    jest.restoreAllMocks();
  });

  it("uninterrupted control saves all 3 answers and real market IDs", async () => {
    await mountPage();
    const played: string[] = [];
    played.push(await lockSafe(host));
    await clickNext(host);
    played.push(await lockSafe(host));
    await clickNext(host);
    played.push(await lockMiss(host));

    expect(savedGames).toHaveLength(1);
    const saved = savedGames[0];
    expect(saved.score).toBe(2);
    expect(saved.correct_count).toBe(2);
    expect(saved.cards_count).toBe(3);
    expect(saved.answers.map((a) => a.card_id)).toEqual(played);
    expect(saved.answers.map((a) => a.market_id)).toEqual(played.map(expectedMarketIdForCardId));
  });

  it("reload on the second reveal keeps both prior answers and saves all 3", async () => {
    await mountPage();
    const played: string[] = [];
    played.push(await lockSafe(host));
    await clickNext(host);
    played.push(await lockSafe(host));

    // Reload while on the second card's reveal screen.
    await mountPage();
    expect(host.querySelector('[data-testid="rodeo-run"]')?.textContent).toBe("2");
    expect(host.querySelector('[data-testid="rodeo-verdict"]')?.textContent).toContain("Safe.");

    await clickNext(host);
    played.push(await lockMiss(host));

    expect(savedGames).toHaveLength(1);
    const saved = savedGames[0];
    expect(saved.score).toBe(2);
    expect(saved.correct_count).toBe(2);
    expect(saved.cards_count).toBe(3);
    expect(saved.answers.map((a) => a.card_id)).toEqual(played);
    expect(saved.answers.map((a) => a.market_id)).toEqual(played.map(expectedMarketIdForCardId));
  });

  it("reload on the next guess after two safe picks saves all 3 answers", async () => {
    await mountPage();
    const played: string[] = [];
    played.push(await lockSafe(host));
    await clickNext(host);
    played.push(await lockSafe(host));
    await clickNext(host);

    // Reload while on the third card's guess screen.
    await mountPage();
    expect(host.querySelector('[data-testid="rodeo-run"]')?.textContent).toBe("2");
    expect(host.querySelector('[data-testid="rodeo-lock"]')).not.toBeNull();

    played.push(await lockMiss(host));

    expect(savedGames).toHaveLength(1);
    const saved = savedGames[0];
    expect(saved.score).toBe(2);
    expect(saved.correct_count).toBe(2);
    expect(saved.cards_count).toBe(3);
    expect(saved.answers.map((a) => a.card_id)).toEqual(played);
    expect(saved.answers.map((a) => a.market_id)).toEqual(played.map(expectedMarketIdForCardId));
  });

  it.each([1, 5])("reload after %i safe pick(s) on reveal or guess preserves full run", async (safeCount) => {
    for (const reloadAt of ["reveal", "guess"] as const) {
      window.localStorage.clear();
      savedGames = [];
      await mountPage();
      const played: string[] = [];
      for (let i = 0; i < safeCount; i += 1) {
        played.push(await lockSafe(host));
        if (i < safeCount - 1) await clickNext(host);
      }
      if (reloadAt === "guess") await clickNext(host);

      await mountPage();
      expect(host.querySelector('[data-testid="rodeo-run"]')?.textContent).toBe(String(safeCount));
      if (reloadAt === "reveal") await clickNext(host);

      played.push(await lockMiss(host));

      expect(savedGames).toHaveLength(1);
      const saved = savedGames[0];
      expect(saved.score).toBe(safeCount);
      expect(saved.correct_count).toBe(safeCount);
      expect(saved.cards_count).toBe(safeCount + 1);
      expect(saved.answers.map((a) => a.card_id)).toEqual(played);
      expect(saved.answers.map((a) => a.market_id)).toEqual(played.map(expectedMarketIdForCardId));
    }
  });

  it("multiple reloads in one run preserve every answer and market ID", async () => {
    await mountPage();
    const played: string[] = [];
    played.push(await lockSafe(host));
    await mountPage();
    await clickNext(host);
    played.push(await lockSafe(host));
    await mountPage();
    await clickNext(host);
    await mountPage();
    played.push(await lockMiss(host));

    expect(savedGames).toHaveLength(1);
    const saved = savedGames[0];
    expect(saved.score).toBe(2);
    expect(saved.correct_count).toBe(2);
    expect(saved.cards_count).toBe(3);
    expect(saved.answers.map((a) => a.card_id)).toEqual(played);
    expect(saved.answers.map((a) => a.market_id)).toEqual(played.map(expectedMarketIdForCardId));
  });

  it("excludes an earlier finished run when resuming the current run after reload", async () => {
    await mountPage();
    // Finish run 1: 1 safe + 1 miss.
    const run1: string[] = [];
    run1.push(await lockSafe(host));
    await clickNext(host);
    run1.push(await lockMiss(host));
    expect(savedGames).toHaveLength(1);
    expect(savedGames[0].answers.map((a) => a.card_id)).toEqual(run1);

    // Start run 2: 2 safe picks, reload mid-run, finish with a miss.
    await clickNext(host);
    const run2: string[] = [];
    run2.push(await lockSafe(host));
    await clickNext(host);
    run2.push(await lockSafe(host));
    await mountPage();
    await clickNext(host);
    run2.push(await lockMiss(host));

    expect(savedGames).toHaveLength(2);
    const second = savedGames[1];
    expect(second.score).toBe(2);
    expect(second.correct_count).toBe(2);
    expect(second.cards_count).toBe(3);
    expect(second.answers.map((a) => a.card_id)).toEqual(run2);
    expect(second.answers.map((a) => a.market_id)).toEqual(run2.map(expectedMarketIdForCardId));
    expect(loadRodeo().plays).toHaveLength(5);
  });

  it("reloading on a miss reveal does not send the finished run twice", async () => {
    await mountPage();
    const run1: string[] = [];
    run1.push(await lockSafe(host));
    await clickNext(host);
    run1.push(await lockSafe(host));
    await clickNext(host);
    run1.push(await lockMiss(host));
    expect(savedGames).toHaveLength(1);

    // Reload while still viewing the miss reveal of run 1.
    await mountPage();
    expect(host.querySelector('[data-testid="rodeo-verdict"]')?.textContent).toContain("run ends");
    expect(savedGames).toHaveLength(1);

    // Ride again -> immediate miss ends run 2 with score 0 and only that 1 card.
    await clickNext(host);
    const run2Card = await lockMiss(host);
    expect(savedGames).toHaveLength(2);
    expect(savedGames[1].score).toBe(0);
    expect(savedGames[1].correct_count).toBe(0);
    expect(savedGames[1].cards_count).toBe(1);
    expect(savedGames[1].answers.map((a) => a.card_id)).toEqual([run2Card]);
    expect(savedGames[1].answers.map((a) => a.market_id)).toEqual([expectedMarketIdForCardId(run2Card)]);
  });
});

describe("currentRunPlays (#16679)", () => {
  const safePlay = (n: number): RodeoPlay => ({
    cardId: `srv-${4500 + n}`,
    topic: "Sports",
    answer: 50,
    guess: 50,
    marketId: String(80000 + n),
  });
  const missPlay = (n: number): RodeoPlay => ({
    cardId: `srv-${4500 + n}`,
    topic: "Sports",
    answer: 50,
    guess: 95,
    marketId: String(80000 + n),
  });

  it("returns empty for no plays, zero run, non-finite run, or a miss-terminated tail", () => {
    expect(currentRunPlays([], 0)).toEqual([]);
    expect(currentRunPlays([], 2)).toEqual([]);
    expect(currentRunPlays([safePlay(1)], 0)).toEqual([]);
    expect(currentRunPlays([safePlay(1)], Number.NaN)).toEqual([]);
    expect(currentRunPlays([safePlay(1)], -3)).toEqual([]);
    expect(currentRunPlays([safePlay(1), safePlay(2), missPlay(3)], 2)).toEqual([]);
  });

  it("returns only the active run's tail plays and preserves marketId", () => {
    const p1 = safePlay(1);
    const p2 = safePlay(2);
    const p5 = safePlay(5);
    expect(currentRunPlays([p1], 1)).toEqual([p1]);
    expect(currentRunPlays([p1, p2], 2)).toEqual([p1, p2]);
    const five = [safePlay(1), safePlay(2), safePlay(3), safePlay(4), p5];
    expect(currentRunPlays(five, 5)).toEqual(five);
    expect(currentRunPlays([p1, missPlay(2), safePlay(3), safePlay(4)], 2)).toEqual([safePlay(3), safePlay(4)]);
    // Never reaches past a miss even if activeRun is stale/too large.
    expect(currentRunPlays([p1, missPlay(2), p5], 4)).toEqual([p5]);
    // Never returns more plays than activeRun even if older safe plays exist.
    expect(currentRunPlays([p1, p2, p5], 1)).toEqual([p5]);
    expect(currentRunPlays([p1, p2], 2.9)).toEqual([p1, p2]);
  });
});
