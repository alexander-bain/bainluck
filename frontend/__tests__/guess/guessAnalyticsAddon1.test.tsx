/** @jest-environment jsdom */
import React, { StrictMode, act } from "react";
import { createRoot } from "react-dom/client";

const mockTrackEvent = jest.fn();

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: (...args: unknown[]) => mockTrackEvent(...args),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/lib/guess/winChance", () => ({
  winChances: (_pack: unknown, entries: unknown[]) =>
    entries.length === 0 ? [] : entries.map(() => 1 / entries.length),
  winChanceHistory: (_pack: unknown, entries: unknown[], upTo: number) =>
    Array.from({ length: upTo + 1 }, () =>
      entries.length === 0 ? [] : entries.map(() => 1 / entries.length),
    ),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import { KNOWN_EVENT_NAMES, sanitizeEvent } from "@/lib/analytics/sanitize";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAILY_PACK: GamePack = { ...GUESS_PACK, id: "2026-11-28", code: "p097" };

function mockJsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

async function flushUi(rounds = 4): Promise<void> {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

function setInputValue(input: HTMLInputElement, value: string): void {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
  setter?.call(input, value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

function trackedEventsOf(name: string): Record<string, unknown>[] {
  return mockTrackEvent.mock.calls
    .filter(([evName]) => evName === name)
    .map(([, params]) => (params ?? {}) as Record<string, unknown>);
}

async function completeCurrentTurn(host: HTMLDivElement): Promise<void> {
  const tapZero = host.querySelector('[data-testid="tap-0"]') as HTMLButtonElement | null;
  if (tapZero) {
    await act(async () => {
      tapZero.click();
    });
  }
  const lockBtn = host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement;
  await act(async () => {
    lockBtn.click();
  });
}

async function advanceReveal(host: HTMLDivElement): Promise<void> {
  const rate1 = host.querySelector('[data-testid="rate-1"]') as HTMLButtonElement | null;
  const nextBtn = host.querySelector('[data-testid="next-button"]') as HTMLButtonElement | null;
  const btn = rate1 ?? nextBtn;
  if (!btn) throw new Error("Expected reveal advance button (rate-1 or next-button)");
  await act(async () => {
    btn.click();
  });
}

function makeSeededPlayers(pack: GamePack, filledCount: number): [ReturnType<typeof emptyEntry>, ReturnType<typeof emptyEntry>] {
  const alex = emptyEntry(pack, "Alex", "here");
  const sam = emptyEntry(pack, "Sam", "here");
  for (let i = 0; i < filledCount; i++) {
    alex.guesses[i] = fullGuess(pack.cards[i]);
    sam.guesses[i] = fullGuess(pack.cards[i]);
  }
  return [alex, sam];
}

function makeBoardAndGroupFetch(): typeof fetch {
  return jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input.toString();
    if (url.includes("/api/guess/board")) {
      return mockJsonResponse(200, {
        day: "2026-11-28",
        page: 1,
        page_size: 20,
        total_count: 1,
        total_pages: 1,
        me: null,
        entries: [],
      });
    }
    if (url.includes("/api/guess/groups/") && init?.method === "POST") {
      return mockJsonResponse(200, {
        day: "2026-11-28",
        group_code: "grp1234",
        entries: [],
      });
    }
    return mockJsonResponse(200, { day: "2026-11-28", group_code: "grp1234", entries: [] });
  }) as typeof fetch;
}

describe("Daily game add-on item 1 — analytics contract & funnel step emission (#12619)", () => {
  const origFetch = globalThis.fetch;
  const origScrollTo = window.scrollTo;
  const origClipboard = navigator.clipboard;
  const origShare = (navigator as Navigator & { share?: unknown }).share;
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot> | null = null;

  beforeEach(() => {
    mockTrackEvent.mockReset();
    window.localStorage.clear();
    saveBetCheckAnswer("no");
    window.history.replaceState(null, "", "/guess");
    window.scrollTo = jest.fn();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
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
    window.scrollTo = origScrollTo;
    Object.defineProperty(navigator, "clipboard", { value: origClipboard, configurable: true });
    Object.defineProperty(navigator, "share", { value: origShare, configurable: true });
    window.localStorage.clear();
  });

  it("registers all 5 events & allowlists all 15 params cleanly through sanitizeEvent without stripping ISO guess_day or passing PII", () => {
    const cases: Array<[string, Record<string, unknown>]> = [
      [
        "guess_game_start",
        { guess_day: "2026-11-28", player_count: 2, has_group: true, is_legacy_pack: false },
      ],
      [
        "guess_card_answer",
        {
          guess_day: "2026-11-28",
          card_index: 3,
          step_index: 1,
          card_kind: "versus",
          seconds_spent: 4.2,
          player_count: 2,
          is_legacy_pack: false,
        },
      ],
      [
        "guess_game_finish",
        {
          guess_day: "2026-11-28",
          total_cards: 15,
          total_seconds: 52,
          score_points: 1120,
          player_count: 2,
          has_group: true,
          is_legacy_pack: false,
        },
      ],
      [
        "guess_board_open",
        {
          guess_day: "2026-11-28",
          board_surface: "results",
          board_trigger: "after_finish",
          has_group: false,
          is_legacy_pack: false,
        },
      ],
      [
        "guess_link_share",
        {
          guess_day: "2026-11-28",
          share_method: "copy",
          share_surface: "step_end",
          has_group: true,
          is_legacy_pack: false,
        },
      ],
    ];

    for (const [name, expected] of cases) {
      expect(KNOWN_EVENT_NAMES.has(name as never)).toBe(true);
      const out = sanitizeEvent(name, {
        ...expected,
        nickname: "Alex",
        email: "alex@example.com",
        user_id: "uid-1",
        url: "https://bainluck.com/guess?group=abc",
      });
      expect(out).not.toBeNull();
      expect(out!.name).toBe(name);
      expect(out!.params).toEqual(expected);
      expect(out!.params.guess_day).toBe("2026-11-28");
    }
  });

  it("tracks start board open/close, 2-player start, and per-card answer once per completed card in pass-and-play", async () => {
    globalThis.fetch = makeBoardAndGroupFetch();

    await act(async () => {
      root?.render(
        <StrictMode>
          <ChanceGame pack={DAILY_PACK} />
        </StrictMode>,
      );
    });
    await flushUi();

    // Opening start board emits guess_board_open (start, toggle); closing does NOT emit again
    const boardToggle = host.querySelector('[data-testid="start-board-toggle"]') as HTMLButtonElement;
    await act(async () => {
      boardToggle.click();
    });
    await flushUi();
    await act(async () => {
      boardToggle.click();
    });
    expect(trackedEventsOf("guess_board_open")).toEqual([
      {
        guess_day: "2026-11-28",
        board_surface: "start",
        board_trigger: "toggle",
        has_group: false,
        is_legacy_pack: false,
      },
    ]);

    // Start 2-player pass-and-play game
    const nameInput = host.querySelector('[data-testid="name-input"]') as HTMLInputElement;
    await act(async () => {
      setInputValue(nameInput, "Alex");
    });
    const addBtn = Array.from(host.querySelectorAll("button")).find((b) => b.textContent?.trim() === "Add") as HTMLButtonElement;
    await act(async () => {
      addBtn.click();
    });
    await act(async () => {
      setInputValue(nameInput, "Sam");
    });
    const startBtn = host.querySelector('[data-testid="start-button"]') as HTMLButtonElement;
    await act(async () => {
      startBtn.click();
    });
    await flushUi();

    expect(trackedEventsOf("guess_game_start")).toEqual([
      {
        guess_day: "2026-11-28",
        player_count: 2,
        has_group: false,
        is_legacy_pack: false,
      },
    ]);

    // Card 1: Turn 0 (Alex) must NOT emit guess_card_answer yet; Turn 1 (Sam) completes it and emits once
    await completeCurrentTurn(host);
    expect(trackedEventsOf("guess_card_answer")).toHaveLength(0);
    await completeCurrentTurn(host);

    const cardAnswers = trackedEventsOf("guess_card_answer");
    expect(cardAnswers).toHaveLength(1);
    expect(cardAnswers[0]).toMatchObject({
      guess_day: "2026-11-28",
      card_index: 1,
      step_index: 1,
      card_kind: DAILY_PACK.cards[0].kind,
      player_count: 2,
      is_legacy_pack: false,
    });
    expect(typeof cardAnswers[0].seconds_spent).toBe("number");

    await advanceReveal(host);
    await flushUi(1);
    expect(trackedEventsOf("guess_game_finish")).toHaveLength(0);
  });

  it("tracks reveal copy and native share failures vs successes and omits step-share on step-end", async () => {
    const mockWriteText = jest.fn(async () => undefined);
    const mockShare = jest.fn(async () => undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: mockWriteText },
      configurable: true,
    });
    Object.defineProperty(navigator, "share", {
      value: mockShare,
      configurable: true,
    });
    globalThis.fetch = makeBoardAndGroupFetch();

    const [alex, sam] = makeSeededPlayers(DAILY_PACK, DAILY_PACK.perRound);
    alex.times = [12];
    sam.times = [14];
    saveGame({
      packId: DAILY_PACK.id,
      groupCode: "",
      joinedGroups: [],
      phase: "reveal",
      index: DAILY_PACK.perRound - 1,
      turn: 0,
      here: [alex, sam],
      link: [],
    });

    await act(async () => {
      root?.render(
        <StrictMode>
          <ChanceGame pack={DAILY_PACK} />
        </StrictMode>,
      );
    });
    await flushUi();

    const carryOnBtn = host.querySelector('[data-testid="carry-on"]') as HTMLButtonElement;
    await act(async () => {
      carryOnBtn.click();
    });
    await flushUi();

    // Rejected clipboard/share must NOT emit guess_link_share
    mockWriteText.mockRejectedValueOnce(new Error("blocked"));
    mockShare.mockRejectedValueOnce(new Error("AbortError"));
    const revealCopy = host.querySelector('[data-testid="reveal-send-game-panel-copy"]') as HTMLButtonElement;
    const revealShare = host.querySelector('[data-testid="reveal-send-game-panel-share"]') as HTMLButtonElement;
    await act(async () => {
      revealCopy.click();
      revealShare.click();
    });
    await flushUi(1);
    expect(trackedEventsOf("guess_link_share")).toHaveLength(0);

    // Resolved copy & share emit once each with card_reveal
    await act(async () => {
      revealCopy.click();
      revealShare.click();
    });
    await flushUi(1);
    expect(trackedEventsOf("guess_link_share")).toEqual([
      {
        guess_day: "2026-11-28",
        share_method: "copy",
        share_surface: "card_reveal",
        has_group: false,
        is_legacy_pack: false,
      },
      {
        guess_day: "2026-11-28",
        share_method: "native_share",
        share_surface: "card_reveal",
        has_group: false,
        is_legacy_pack: false,
      },
    ]);

    const nextBtn = host.querySelector('[data-testid="next-button"]') as HTMLButtonElement;
    await act(async () => {
      nextBtn.click();
    });
    await flushUi(1);
    expect(host.querySelector('[data-testid="step-end"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="step-share"]')).toBeNull();

    const roundBtn = host.querySelector('[data-testid="round-button"]') as HTMLButtonElement;
    await act(async () => {
      roundBtn.click();
    });
    await flushUi(1);
    expect(trackedEventsOf("guess_game_finish")).toHaveLength(0);
  });

  it("tracks card 15 step 3 answer, game finish, single results board open on auto-created groupCode, and results copy/share", async () => {
    const mockWriteText = jest.fn(async () => undefined);
    const mockShare = jest.fn(async () => undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: mockWriteText },
      configurable: true,
    });
    Object.defineProperty(navigator, "share", {
      value: mockShare,
      configurable: true,
    });
    globalThis.fetch = makeBoardAndGroupFetch();

    const [alex, sam] = makeSeededPlayers(DAILY_PACK, DAILY_PACK.cards.length - 1);
    alex.times = [10, 12];
    sam.times = [11, 13];
    saveGame({
      packId: DAILY_PACK.id,
      groupCode: "",
      joinedGroups: [],
      phase: "play",
      index: DAILY_PACK.cards.length - 1,
      turn: 0,
      here: [alex, sam],
      link: [],
    });

    await act(async () => {
      root?.render(
        <StrictMode>
          <ChanceGame pack={DAILY_PACK} />
        </StrictMode>,
      );
    });
    await flushUi();

    const carryOnBtn = host.querySelector('[data-testid="carry-on"]') as HTMLButtonElement;
    await act(async () => {
      carryOnBtn.click();
    });
    await flushUi();

    // Complete final card (card 15, step 3)
    await completeCurrentTurn(host);
    expect(trackedEventsOf("guess_card_answer")).toHaveLength(0);
    await completeCurrentTurn(host);

    const cardAnswers = trackedEventsOf("guess_card_answer");
    expect(cardAnswers).toHaveLength(1);
    expect(cardAnswers[0]).toMatchObject({
      guess_day: "2026-11-28",
      card_index: 15,
      step_index: 3,
      card_kind: DAILY_PACK.cards[14].kind,
      player_count: 2,
      is_legacy_pack: false,
    });

    await advanceReveal(host);
    // Call 257 (#15273 Block 11): card 15 reveal transitions straight to results with no round stop.
    expect(host.querySelector('[data-testid="round-button"]')).toBeNull();

    const finishes = trackedEventsOf("guess_game_finish");
    expect(finishes).toHaveLength(1);
    expect(finishes[0]).toMatchObject({
      guess_day: "2026-11-28",
      total_cards: 15,
      player_count: 2,
      has_group: false,
      is_legacy_pack: false,
    });
    expect(typeof finishes[0].score_points).toBe("number");
    expect(typeof finishes[0].total_seconds).toBe("number");

    // Auto-generated groupCode on results must NOT emit a duplicate results guess_board_open
    expect(trackedEventsOf("guess_board_open")).toEqual([
      {
        guess_day: "2026-11-28",
        board_surface: "results",
        board_trigger: "after_finish",
        has_group: false,
        is_legacy_pack: false,
      },
    ]);

    // Results share & copy emit with results surface + auto-generated group code
    const all15Btn = host.querySelector('[data-testid="share-mode-all15"]') as HTMLButtonElement | null;
    if (all15Btn) {
      await act(async () => {
        all15Btn.click();
      });
    }
    const resCopy = host.querySelector('[data-testid="share-panel-copy"]') as HTMLButtonElement;
    const resShare = host.querySelector('[data-testid="share-panel-share"]') as HTMLButtonElement;
    await act(async () => {
      resCopy.click();
      resShare.click();
    });
    await flushUi(1);
    expect(trackedEventsOf("guess_link_share")).toEqual([
      {
        guess_day: "2026-11-28",
        share_method: "copy",
        share_surface: "results",
        has_group: true,
        is_legacy_pack: false,
      },
      {
        guess_day: "2026-11-28",
        share_method: "native_share",
        share_surface: "results",
        has_group: true,
        is_legacy_pack: false,
      },
    ]);
  });

  it("does NOT emit guess_game_start on Carry on and tracks revisit on saved finished game without guess_game_finish", async () => {
    const partialEntry = emptyEntry(DAILY_PACK, "Alex", "here");
    partialEntry.guesses[0] = fullGuess(DAILY_PACK.cards[0]);
    saveGame({
      packId: DAILY_PACK.id,
      groupCode: "grp9999",
      joinedGroups: [],
      phase: "play",
      index: 1,
      turn: 0,
      here: [partialEntry],
      link: [],
    });

    globalThis.fetch = jest.fn(async () =>
      mockJsonResponse(200, { day: "2026-11-28", group_code: "grp9999", entries: [], total_count: 0, total_pages: 1, page: 1, page_size: 20, me: null }),
    ) as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} initialGroupCode="grp9999" />);
    });
    await flushUi();

    const carryOnBtn = host.querySelector('[data-testid="carry-on"]') as HTMLButtonElement;
    await act(async () => {
      carryOnBtn.click();
    });
    await flushUi();
    expect(trackedEventsOf("guess_game_start")).toHaveLength(0);

    // Revisit a saved finished game -> results board open fires with trigger="revisit", zero finish events
    await act(async () => {
      root?.unmount();
    });
    mockTrackEvent.mockReset();

    const finishedEntry = {
      ...emptyEntry(DAILY_PACK, "Alex", "here"),
      guesses: DAILY_PACK.cards.map((c) => fullGuess(c)),
    };
    saveGame({
      packId: DAILY_PACK.id,
      groupCode: "grp9999",
      joinedGroups: ["grp9999"],
      phase: "results",
      index: 14,
      turn: 0,
      here: [finishedEntry],
      link: [],
    });

    root = createRoot(host);
    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} initialGroupCode="grp9999" />);
    });
    await flushUi();

    expect(trackedEventsOf("guess_game_finish")).toHaveLength(0);
    expect(trackedEventsOf("guess_board_open")).toEqual([
      {
        guess_day: "2026-11-28",
        board_surface: "results",
        board_trigger: "revisit",
        has_group: true,
        is_legacy_pack: false,
      },
    ]);
  });
});
