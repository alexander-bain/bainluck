/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

const mockTrackDoorTap = jest.fn();
const mockTrackGateShown = jest.fn();
const mockTrackGateTap = jest.fn();

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: jest.fn(),
}));

jest.mock("@/lib/guess/analytics", () => {
  const actual = jest.requireActual("@/lib/guess/analytics");
  return {
    ...actual,
    trackGuessStartDoorTap: (...args: unknown[]) => mockTrackDoorTap(...args),
    trackGuessSignInGateShown: (...args: unknown[]) => mockTrackGateShown(...args),
    trackGuessSignInGateTap: (...args: unknown[]) => mockTrackGateTap(...args),
  };
});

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

interface MockAuthState {
  user: null | { uid: string };
  isLoading: boolean;
  isAuthenticated: boolean;
  isAuthAvailable: boolean;
  authError: string | null;
  signInWithGoogle: jest.Mock;
  signInWithApple: jest.Mock;
  signOut: jest.Mock;
  getToken: jest.Mock;
}

let mockAuth: MockAuthState | null = null;

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => mockAuth,
}));

jest.mock("@/lib/firebase", () => ({
  preloadFirebaseAuth: jest.fn().mockResolvedValue(undefined),
  BACKEND_AUTH_KEY: "bainluck_backendAuth",
  getIdTokenAfterAuthReady: jest.fn().mockResolvedValue(null),
}));

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({
    href,
    children,
    onClick,
    ...rest
  }: {
    href: string;
    children: React.ReactNode;
    onClick?: (e: React.MouseEvent<HTMLAnchorElement>) => void;
  }) => (
    <a
      href={href}
      onClick={(e) => {
        e.preventDefault();
        onClick?.(e);
      }}
      {...rest}
    >
      {children}
    </a>
  ),
}));

import { RODEO_WAY } from "@/app/guess/waysCopy";
import ChanceGame from "@/app/guess/ChanceGame";
import RodeoPage from "@/app/guess/rodeo/page";
import ShowdownPage from "@/app/guess/showdown/page";
import StartPage from "@/app/guess/start/StartPageClient";
import { emptyEntry, fullGuess, totalPoints } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY_PACK: GamePack = { ...GUESS_PACK, id: "2025-11-15", code: "p148" };
const FULL_ANSWERS: number[] = DAY_PACK.cards.map((c) => fullGuess(c));

function makeEntry(name: string, from: "here" | "server", entryId?: number) {
  return {
    ...emptyEntry(DAY_PACK, name, from),
    ...(entryId !== undefined ? { entryId } : {}),
    guesses: [...FULL_ANSWERS],
    times: [10, 10, 10],
  };
}

function buildAuth(overrides: Partial<MockAuthState> = {}): MockAuthState {
  return {
    user: null,
    isLoading: false,
    isAuthenticated: false,
    isAuthAvailable: true,
    authError: null,
    signInWithGoogle: jest.fn().mockResolvedValue(undefined),
    signInWithApple: jest.fn().mockResolvedValue(undefined),
    signOut: jest.fn().mockResolvedValue(undefined),
    getToken: jest.fn().mockResolvedValue(null),
    ...overrides,
  };
}

function mockJsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

async function flushUi(rounds = 5): Promise<void> {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

describe("#14966 first run, Start-first, and results panel (678, 679: A, 680: A, 692: C, Call 191)", () => {
  const origFetch = globalThis.fetch;
  const origMatchMedia = window.matchMedia;
  const origScrollTo = window.scrollTo;
  let container: HTMLDivElement | null = null;
  let root: Root | null = null;

  beforeEach(() => {
    window.localStorage.clear();
    window.scrollTo = jest.fn();
    mockTrackDoorTap.mockClear();
    mockTrackGateShown.mockClear();
    mockTrackGateTap.mockClear();
    mockAuth = buildAuth();
    window.history.replaceState({}, "", "/guess");
    container = document.createElement("div");
    document.body.appendChild(container);
  });

  afterEach(() => {
    if (root) {
      act(() => {
        root?.unmount();
      });
      root = null;
    }
    container?.remove();
    container = null;
    globalThis.fetch = origFetch;
    window.matchMedia = origMatchMedia;
    window.scrollTo = origScrollTo;
  });

  function setupApiMocks(options: {
    groupEntries?: Array<{
      entry_id: number;
      nickname: string;
      answers: (number | null)[];
      step_times: number[];
      points: number;
      step_points: number[];
      step_labels: string[];
      total_time_seconds: number;
    }>;
    extraBoardEntries?: Array<{
      entry_id: number;
      nickname: string;
      points: number;
      step_points: number[];
      step_labels: string[];
      total_time_seconds: number;
    }>;
  } = {}): void {
    const baseEntries = options.groupEntries ?? [];
    const extraBoardEntries = options.extraBoardEntries ?? [];
    const boardSeedEntries = [...baseEntries, ...extraBoardEntries];
    const answers = FULL_ANSWERS;
    const stepPts = [40, 60, 80];
    const pts = stepPts.reduce((a, b) => a + b, 0);
    globalThis.fetch = (async (url: string, init?: RequestInit) => {
      const s = String(url);
      if (s.includes("/api/guess/return-forecast")) {
        return mockJsonResponse(200, {
          day: DAY_PACK.id,
          mode: "guest",
          stage: "first_session",
          pct: null,
          basis: "",
        });
      }
      if (s.includes("/api/guess/board")) {
        return mockJsonResponse(200, {
          day: DAY_PACK.id,
          edition_code: DAY_PACK.code,
          steps: DAY_PACK.steps.map((st) => ({ name: st.name })),
          total_count: boardSeedEntries.length + 1,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [
            ...boardSeedEntries.map((e, idx) => ({
              entry_id: e.entry_id,
              rank: idx + 1,
              nickname: e.nickname,
              points: e.points,
              step_points: e.step_points,
              step_labels: e.step_labels,
              total_time_seconds: e.total_time_seconds,
            })),
            {
              entry_id: 901,
              rank: boardSeedEntries.length + 1,
              nickname: "Player 4821",
              points: pts,
              step_points: stepPts,
              step_labels: ["4 of 5", "3 of 5", "80"],
              total_time_seconds: 30,
            },
          ],
          me: {
            entry_id: 901,
            rank: boardSeedEntries.length + 1,
            nickname: "Player 4821",
            points: pts,
            step_points: stepPts,
            step_labels: ["4 of 5", "3 of 5", "80"],
            total_time_seconds: 30,
          },
        });
      }
      if (s.includes("/api/guess/groups/") && (init?.method ?? "GET").toUpperCase() === "POST") {
        const parsed = JSON.parse(String(init?.body ?? "{}")) as { nickname?: string };
        const sentName = parsed.nickname ?? "Player 4821";
        return mockJsonResponse(201, {
          day: DAY_PACK.id,
          edition_code: DAY_PACK.code,
          group_code: "grp14966aa",
          entry_id: 901,
          entry_key: "signed-key-14966-demo-0001",
          entries: [
            ...baseEntries,
            {
              entry_id: 901,
              nickname: sentName,
              answers,
              step_times: [10, 10, 10],
              points: pts,
              step_points: stepPts,
              step_labels: ["4 of 5", "3 of 5", "80"],
              total_time_seconds: 30,
            },
          ],
        });
      }
      if (s.includes("/api/guess/groups/") && (!init || init.method === undefined || init.method === "GET")) {
        return mockJsonResponse(200, {
          day: DAY_PACK.id,
          edition_code: DAY_PACK.code,
          group_code: "grp14966aa",
          entries: baseEntries.length
            ? baseEntries
            : [
                {
                  entry_id: 801,
                  nickname: "Sam",
                  answers,
                  step_times: [10, 10, 10],
                  points: pts + 15,
                  step_points: stepPts,
                  step_labels: ["5 of 5", "3 of 5", "80"],
                  total_time_seconds: 30,
                },
              ],
        });
      }
      if (s.includes("/api/guess/rodeo/cards")) {
        return mockJsonResponse(503, {});
      }
      return mockJsonResponse(200, { ok: true });
    }) as typeof fetch;
  }

  it("item 1 & 2 (678 + 709: D/B): both start screens render the shared first-screen tagline and trim 'Just a fun quiz.' while Rodeo/Showdown keep it whole", async () => {
    setupApiMocks();
    root = createRoot(container!);

    await act(async () => {
      root!.render(<StartPage />);
    });
    await flushUi();

    const startTagline = container!.querySelector('[data-testid="start-tagline"]');
    expect(startTagline?.textContent).toBe(
      "Guess what the world thinks will happen. Beat Pure Luck, then beat the people you know.",
    );
    expect(startTagline?.textContent).not.toContain("Just for fun");
    expect(container!.querySelector('[data-testid="start-not-betting"]')?.textContent).toBe(
      "Nothing to bet, nothing to buy.",
    );
    expect(RODEO_WAY.line).toBe(
      "Sliders, one after another. Stay within 20 points of the world's number and the run goes on. Your handicap is your average miss: lower is better.",
    );
    expect(container!.textContent).not.toContain("Just a fun quiz.");

    await act(async () => {
      root!.render(<ChanceGame pack={DAY_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();

    const homeTagline = container!.querySelector('[data-testid="home-tagline"]');
    expect(homeTagline?.textContent).toBe(
      "Guess what the world thinks will happen. Beat Pure Luck, then beat the people you know.",
    );
    expect(homeTagline?.textContent).not.toContain("Just for fun");
    expect(container!.textContent).toContain("15 cards in 3 steps.");
    expect(container!.querySelector('[data-testid="home-not-betting"]')?.textContent).toBe(
      "Nothing to bet, nothing to buy.",
    );
    expect(container!.textContent).not.toContain("Just a fun quiz.");

    // Rodeo and Showdown keep the whole sentence.
    await act(async () => {
      root!.render(<RodeoPage />);
    });
    await flushUi();
    expect(container!.textContent).toContain("Nothing to bet, nothing to buy. Just a fun quiz.");

    await act(async () => {
      root!.render(<ShowdownPage />);
    });
    await flushUi();
    expect(container!.textContent).toContain("Nothing to bet, nothing to buy. Just a fun quiz.");
  });

  it("item 3 (680: A): Start comes before the optional name row, removes 'Who is playing on this phone?', and starts in one tap", async () => {
    setupApiMocks();
    root = createRoot(container!);
    await act(async () => {
      root!.render(<ChanceGame pack={DAY_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();

    expect(container!.textContent).not.toContain("Who is playing on this phone?");
    expect(container!.textContent).not.toContain("Who is playing?");

    const startBtn = container!.querySelector<HTMLButtonElement>('[data-testid="start-button"]');
    const nameLabel = container!.querySelector<HTMLLabelElement>('label[for="guess-name"]');
    const nameInput = container!.querySelector<HTMLInputElement>('[data-testid="name-input"]');
    const nameNotice = container!.querySelector<HTMLElement>('[data-testid="name-board-notice"]');
    expect(startBtn).not.toBeNull();
    expect(nameLabel?.textContent?.trim()).toBe("Your name on the board (optional)");
    expect(nameInput).not.toBeNull();
    expect(nameNotice?.textContent?.trim()).toBe("A nickname is fine. Add more names to pass one phone around.");
    expect(nameNotice?.className).toContain("text-text-primary");
    expect(nameNotice?.className).not.toContain("text-text-secondary");
    expect(container!.textContent).not.toContain("No name needed.");

    // Start button precedes the optional name label in document order.
    const pos = startBtn!.compareDocumentPosition(nameLabel!);
    expect((pos & Node.DOCUMENT_POSITION_FOLLOWING) !== 0).toBe(true);

    // Clicking Start without entering any name opens card 1 immediately.
    saveBetCheckAnswer("no");
    await act(async () => {
      startBtn!.click();
    });
    await flushUi();
    expect(container!.querySelector('[data-testid="card"]')).not.toBeNull();
  });

  it("item 4 signed out (679: A + 692: C + Call 191): shows board with own row marked, then 'Two more ways to play' ending in Sign in -> two choices + Free.", async () => {
    setupApiMocks({
      extraBoardEntries: [
        {
          entry_id: 900,
          nickname: "Maya",
          points: 190,
          step_points: [50, 60, 80],
          step_labels: ["5 of 5", "3 of 5", "80"],
          total_time_seconds: 25,
        },
      ],
    });
    const me = makeEntry("Player 4821", "here", 901);
    saveGame({
      packId: DAY_PACK.id,
      phase: "results",
      index: DAY_PACK.cards.length - 1,
      turn: 0,
      here: [me],
      link: [],
      groupCode: null,
    });

    root = createRoot(container!);
    await act(async () => {
      root!.render(<ChanceGame pack={DAY_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();

    const context = container!.querySelector('[data-testid="results-board-context"]');
    expect(context?.textContent).toBe("Your score is on today's board.");
    expect(container!.querySelector('[data-testid="public-board-row-me"]')).not.toBeNull();
    expect(container!.querySelector('[data-testid="public-board-you-badge"]')?.textContent).toBe("You");

    const panel = container!.querySelector('[data-testid="results-more-ways"]');
    expect(panel).not.toBeNull();
    expect(container!.textContent).not.toContain("Make Bain Luck yours");
    expect(panel!.textContent).toContain("Two more ways to play");
    expect(panel!.textContent).toContain("Keep going: the Rodeo");
    expect(panel!.textContent).toContain(
      "Sliders, one after another. Stay within 20 points and the run goes on.",
    );
    expect(panel!.textContent).not.toContain("Your handicap is your average miss: lower is better.");
    expect(panel!.textContent).toContain("Play it with someone: Showdown");
    expect(panel!.textContent).toContain(
      "Ten sliders, one phone, no clock. The lowest average miss wins.",
    );
    const rodeoDesc = panel!.querySelector('[data-testid="results-way-rodeo"]')?.children[1];
    const showdownDesc = panel!.querySelector('[data-testid="results-way-showdown"]')?.children[1];
    expect(rodeoDesc?.className).toContain("text-text-primary");
    expect(rodeoDesc?.className).not.toContain("text-text-secondary");
    expect(showdownDesc?.className).toContain("text-text-primary");
    expect(showdownDesc?.className).not.toContain("text-text-secondary");

    // Signed out: each game row is still a working link to /guess/rodeo and /guess/showdown.
    const signedOutRodeo = panel!.querySelector<HTMLAnchorElement>('[data-testid="results-way-rodeo"]');
    const signedOutShowdown = panel!.querySelector<HTMLAnchorElement>('[data-testid="results-way-showdown"]');
    expect(signedOutRodeo?.tagName).toBe("A");
    expect(signedOutRodeo?.getAttribute("href")).toBe("/guess/rodeo");
    expect(signedOutShowdown?.tagName).toBe("A");
    expect(signedOutShowdown?.getAttribute("href")).toBe("/guess/showdown");
    signedOutRodeo!.addEventListener("click", (e) => e.preventDefault());
    signedOutShowdown!.addEventListener("click", (e) => e.preventDefault());
    await act(async () => {
      signedOutRodeo!.click();
    });
    expect(mockTrackDoorTap).toHaveBeenCalledWith({ door: "rodeo", played_today: true });
    await act(async () => {
      signedOutShowdown!.click();
    });
    expect(mockTrackDoorTap).toHaveBeenCalledWith({ door: "showdown", played_today: true });
    expect(panel!.textContent).not.toMatch(/Discover|teams/i);

    // Order: board precedes "Two more ways to play".
    const publicBoard = container!.querySelector('[data-testid="public-board"]')!;
    expect((publicBoard.compareDocumentPosition(panel!) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0).toBe(true);

    // Signed out ask at the end of the panel (Call 196): both sentences in order, no trailing "Free." below button.
    const ask = container!.querySelector('[data-testid="results-sign-in-ask"]')!;
    const playLine = container!.querySelector<HTMLElement>('[data-testid="results-sign-in-play-line"]')!;
    const profileLine = container!.querySelector<HTMLElement>('[data-testid="results-sign-in-profile-line"]')!;
    const signInBtn = container!.querySelector<HTMLButtonElement>('[data-testid="results-sign-in-button"]')!;
    expect(playLine.textContent).toBe("Sign in to play. Free.");
    expect(playLine.className).toContain("font-bold");
    expect(profileLine.textContent).toBe("Add today's answers to your profile.");
    expect(profileLine.className).not.toContain("font-bold");
    expect(profileLine.className).not.toContain("font-black");
    expect((playLine.compareDocumentPosition(profileLine) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0).toBe(true);
    expect((profileLine.compareDocumentPosition(signInBtn) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0).toBe(true);
    expect(ask.textContent?.match(/Free\./g)?.length ?? 0).toBe(1);
    expect(signInBtn.textContent).toBe("Sign in");
    expect(container!.querySelector('[data-testid="results-sign-in-apple"]')).toBeNull();

    await act(async () => {
      signInBtn!.click();
    });
    await flushUi();

    expect(mockTrackGateShown).toHaveBeenCalledWith({ game: "rodeo" });
    const appleBtn = container!.querySelector<HTMLButtonElement>('[data-testid="results-sign-in-apple"]');
    const googleBtn = container!.querySelector<HTMLButtonElement>('[data-testid="results-sign-in-google"]');
    expect(appleBtn?.textContent).toBe("Continue with Apple");
    expect(googleBtn?.textContent).toBe("Continue with Google");

    await act(async () => {
      googleBtn!.click();
    });
    expect(mockTrackGateTap).toHaveBeenCalledWith({ game: "rodeo", action: "google" });
    expect(mockAuth!.signInWithGoogle).toHaveBeenCalledTimes(1);
  });

  it("item 4 signed in (679: A + 692: C): shows no ask and links each game's line directly to that game", async () => {
    setupApiMocks();
    mockAuth = buildAuth({ isAuthenticated: true, user: { uid: "u-15024" } });
    const me = makeEntry("Maya", "here", 901);
    saveGame({
      packId: DAY_PACK.id,
      phase: "results",
      index: DAY_PACK.cards.length - 1,
      turn: 0,
      here: [me],
      link: [],
      groupCode: null,
    });

    root = createRoot(container!);
    await act(async () => {
      root!.render(<ChanceGame pack={DAY_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();

    const panel = container!.querySelector('[data-testid="results-more-ways"]')!;
    expect(panel.textContent).toContain("Two more ways to play");
    expect(container!.querySelector('[data-testid="results-sign-in-ask"]')).toBeNull();
    expect(panel.textContent).not.toContain("Add today's answers to your profile.");
    expect(panel.textContent).not.toContain("Sign in");
    expect(panel.textContent).not.toContain("Free.");

    const rodeoLink = panel.querySelector<HTMLAnchorElement>('[data-testid="results-way-rodeo"]');
    const showdownLink = panel.querySelector<HTMLAnchorElement>('[data-testid="results-way-showdown"]');
    expect(rodeoLink?.getAttribute("href")).toBe("/guess/rodeo");
    expect(showdownLink?.getAttribute("href")).toBe("/guess/showdown");
    rodeoLink!.addEventListener("click", (e) => e.preventDefault());
    showdownLink!.addEventListener("click", (e) => e.preventDefault());

    await act(async () => {
      rodeoLink!.click();
    });
    expect(mockTrackDoorTap).toHaveBeenCalledWith({ door: "rodeo", played_today: true });

    await act(async () => {
      showdownLink!.click();
    });
    expect(mockTrackDoorTap).toHaveBeenCalledWith({ door: "showdown", played_today: true });
  });

  it("item 4 invite (692: C): shows 'See how you and Sam did.' with the sender's name", async () => {
    const samAnswers = FULL_ANSWERS;
    const pts = totalPoints(DAY_PACK, makeEntry("Sam", "server", 801));
    setupApiMocks({
      groupEntries: [
        {
          entry_id: 801,
          nickname: "Sam",
          answers: samAnswers,
          step_times: [9, 10, 11],
          points: pts,
          step_points: [40, 60, 80],
          step_labels: ["4 of 5", "3 of 5", "80"],
          total_time_seconds: 30,
        },
      ],
    });
    window.history.replaceState({}, "", `/guess?group=grp14966aa&day=${DAY_PACK.id}&n=Sam&s=${pts}`);
    const me = makeEntry("Devon", "here", 901);
    saveGame({
      packId: DAY_PACK.id,
      phase: "results",
      index: DAY_PACK.cards.length - 1,
      turn: 0,
      here: [me],
      link: [],
      groupCode: "grp14966aa",
      joinedGroups: ["grp14966aa"],
    });

    root = createRoot(container!);
    await act(async () => {
      root!.render(<ChanceGame pack={DAY_PACK} initialGroupCode="grp14966aa" isLegacyPack={false} isToday={true} />);
    });
    await flushUi();

    expect(container!.querySelector('[data-testid="results-board-context"]')?.textContent).toBe(
      "See how you and Sam did.",
    );
  });
});
