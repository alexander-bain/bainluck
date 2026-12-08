/** @jest-environment jsdom */

// Fable's follow-up polish items + owner additions (Mon Dec 7):
// 1. "bet" is bold (`<strong className="font-black">bet</strong>`) in the bet-check question.
// 2. Call 207 amended: "Easy", "Medium", "Hard" sit under the three groups of marks,
//    with the step in play in `text-text-primary`.
// 3. No duplicate "EASY" / step eyebrow above `step-headline` on `phase === "round"`.
// 4. Question screen (`bet-check-screen`) and step-end screen (`step-end-screen`)
//    each take full phone height (`min-h-[calc(100svh-5rem)]`) so footer sits below the fold.
// 5. Result totals line (`results-totals-line`) uses `text-text-primary`.
// 6. Call 208: Play tab (`DesktopNav` and `BottomNav`) leads an unplayed visitor with no
//    pending group link to `/guess/start`, keeps `/guess?group=...` for a waiting group,
//    and opens `/guess` once today's game is finished.

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

let mockPathname = "/";
const mockTrack = jest.fn();

jest.mock("next/navigation", () => ({
  usePathname: () => mockPathname,
}));

jest.mock("@/components/Analytics", () => ({
  useAnalyticsContext: () => ({ track: mockTrack }),
}));

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: jest.fn(),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useOptionalAuthContext: () => null,
}));

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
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
import BottomNav from "@/components/BottomNav";
import DesktopNav from "@/components/DesktopNav";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import {
  clearPendingGroup,
  loadTodayPendingPlayHref,
  pacificTodayPackId,
  saveBetCheckAnswer,
  saveGame,
  savePendingGroup,
} from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY_PACK: GamePack = { ...GUESS_PACK, id: "2025-11-15", code: "p145" };

async function flushUi(rounds = 4): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

describe("Call 208 + amended Call 207 + question/step-end/results polish", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    localStorage.clear();
    mockPathname = "/";
    mockTrack.mockReset();
    window.scrollTo = jest.fn();
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/guess/board")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ day: DAY_PACK.id, edition_code: DAY_PACK.code, total_count: 0, page: 1, page_size: 20, total_pages: 1, entries: [], me: null }),
        } as Response;
      }
      return { ok: true, status: 200, json: async () => ({ ok: true }) } as Response;
    }) as typeof fetch;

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
    host?.remove();
  });

  it("Call 208: Play tab routes unplayed visitors without a group link to /guess/start, keeps group links, and links to /guess once played today", async () => {
    const todayId = pacificTodayPackId();
    expect(loadTodayPendingPlayHref()).toBe("/guess/start");

    await act(async () => {
      root?.render(
        <>
          <DesktopNav />
          <BottomNav />
        </>,
      );
    });
    await flushUi();

    const readPlayLinks = () =>
      Array.from(host.querySelectorAll("a"))
        .filter((a) => (a.textContent ?? "").includes("Play"))
        .map((a) => a.getAttribute("href"));

    expect(readPlayLinks()).toEqual(["/guess/start", "/guess/start"]);

    await act(async () => {
      savePendingGroup(todayId, "grpopen1");
    });
    await flushUi();
    expect(loadTodayPendingPlayHref()).toBe(`/guess?group=grpopen1&day=${encodeURIComponent(todayId)}`);
    expect(readPlayLinks()).toEqual([
      `/guess?group=grpopen1&day=${encodeURIComponent(todayId)}`,
      `/guess?group=grpopen1&day=${encodeURIComponent(todayId)}`,
    ]);

    await act(async () => {
      clearPendingGroup(todayId);
      saveGame({
        packId: todayId,
        phase: "results",
        index: 14,
        turn: 0,
        here: [],
        link: [],
      });
    });
    await flushUi();
    expect(loadTodayPendingPlayHref()).toBe("/guess");
    expect(readPlayLinks()).toEqual(["/guess", "/guess"]);
  });

  it("renders bold 'bet' in question + full viewport wrapper on bet-check screen", async () => {
    await act(async () => {
      root?.render(<ChanceGame pack={DAY_PACK} autoStartFromDoor />);
    });
    await flushUi();

    const screen = host.querySelector('[data-testid="bet-check-screen"]') as HTMLElement | null;
    expect(screen?.className).toContain("min-h-[calc(100svh-5rem)]");

    const gate = host.querySelector('[data-testid="bet-check-gate"]') as HTMLElement | null;
    expect(gate).not.toBeNull();
    const strong = gate?.querySelector("strong");
    expect(strong?.textContent).toBe("bet");
    expect(strong?.className).toContain("font-black");
  });

  it("amended Call 207: shows Easy/Medium/Hard under the 3 mark groups with the active step in primary text color", async () => {
    saveBetCheckAnswer("no");
    const entry = emptyEntry(DAY_PACK, "You", "here");
    for (let i = 0; i < 6; i += 1) {
      entry.guesses[i] = fullGuess(DAY_PACK.cards[i]);
    }
    saveGame({
      packId: DAY_PACK.id,
      groupCode: null,
      joinedGroups: [],
      phase: "play",
      index: 6, // Medium card 7 of 15
      turn: 0,
      here: [entry],
      link: [],
    });

    await act(async () => {
      root?.render(<ChanceGame pack={DAY_PACK} autoStartFromDoor />);
    });
    await flushUi();
    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="carry-on"]')?.click();
    });
    await flushUi();

    const lbl1 = host.querySelector('[data-testid="card-progress-step-label-1"]');
    const lbl2 = host.querySelector('[data-testid="card-progress-step-label-2"]');
    const lbl3 = host.querySelector('[data-testid="card-progress-step-label-3"]');
    expect(lbl1?.textContent).toBe("Easy");
    expect(lbl2?.textContent).toBe("Medium");
    expect(lbl3?.textContent).toBe("Hard");
    expect(lbl1?.getAttribute("data-active")).toBe("false");
    expect(lbl2?.getAttribute("data-active")).toBe("true");
    expect(lbl3?.getAttribute("data-active")).toBe("false");
    expect(lbl1?.className).toContain("text-text-secondary");
    expect(lbl2?.className).toContain("text-text-primary");
    expect(lbl3?.className).toContain("text-text-secondary");
  });

  it("omits duplicate step eyebrow and uses phone-height wrapper on step-end, and primary color on results totals line", async () => {
    saveBetCheckAnswer("no");
    const entry = emptyEntry(DAY_PACK, "You", "here");
    for (let i = 0; i < 5; i += 1) {
      entry.guesses[i] = fullGuess(DAY_PACK.cards[i]);
      entry.times[i] = 10;
    }
    saveGame({
      packId: DAY_PACK.id,
      groupCode: null,
      joinedGroups: [],
      phase: "round",
      index: 4,
      turn: 0,
      here: [entry],
      link: [],
    });

    await act(async () => {
      root?.render(<ChanceGame pack={DAY_PACK} autoStartFromDoor />);
    });
    await flushUi();
    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="carry-on"]')?.click();
    });
    await flushUi();

    const stepEndScreen = host.querySelector('[data-testid="step-end-screen"]') as HTMLElement | null;
    expect(stepEndScreen?.className).toContain("min-h-[calc(100svh-5rem)]");

    const stepHeadline = host.querySelector('[data-testid="step-headline"]') as HTMLElement | null;
    expect(stepHeadline?.textContent).toBe("Easy: 5 of 5. 10 cards to go.");
    const siblingChildren = stepHeadline?.parentElement?.children;
    // Headline sits first (no uppercase eyebrow div above it)
    expect(siblingChildren?.[0]).toBe(stepHeadline);

    // Check results-totals-line uses text-text-primary
    await act(async () => {
      root?.unmount();
    });
    root = createRoot(host);
    const done = { ...entry, guesses: DAY_PACK.cards.map((c) => fullGuess(c)), times: [10, 12, 14] };
    saveGame({
      packId: DAY_PACK.id,
      groupCode: null,
      joinedGroups: [],
      phase: "results",
      index: DAY_PACK.cards.length - 1,
      turn: 0,
      here: [done],
      link: [],
    });
    await act(async () => {
      root?.render(<ChanceGame pack={DAY_PACK} autoStartFromDoor />);
    });
    await flushUi(4);

    const totalsLine = host.querySelector('[data-testid="results-totals-line"]') as HTMLElement | null;
    expect(totalsLine).not.toBeNull();
    expect(totalsLine?.className).toContain("text-text-primary");
    expect(totalsLine?.className).not.toContain("text-text-secondary");
  });
});
