/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

const mockAuthState = {
  user: null as { displayName?: string | null; uid?: string } | null,
  isAuthenticated: false,
  isLoading: false,
  isAuthAvailable: true,
  authError: null as string | null,
  signInWithGoogle: jest.fn(),
  signInWithApple: jest.fn(),
  getToken: jest.fn(async () => null),
};

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => mockAuthState,
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: jest.fn(),
}));

jest.mock("@/lib/firebase", () => ({
  ...jest.requireActual("@/lib/firebase"),
  getIdTokenAfterAuthReady: jest.fn(async () => "adm-tok"),
  preloadFirebaseAuth: jest.fn(async () => {}),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import { ComeBackAskCard } from "@/app/guess/BackTomorrowChecklist";
import { formatAverageScore } from "@/app/guess/SignedInStatsPanel";
import { findBannedCopy } from "@/lib/copyBans";
import {
  emptyEntry,
  fullGuess,
  hoursUntilNextDailyCards,
  pureLuckBeatChancePerHundred,
  pureLuckBeatSentence,
  stepScore,
  totalPoints,
} from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function makeInventedPack(): GamePack {
  return {
    ...GUESS_PACK,
    id: "2024-01-15",
    code: "p1",
    cards: GUESS_PACK.cards.map((c, idx) => ({
      ...c,
      id: `sl1-${idx + 1}`,
      prompt: `Invented prompt ${idx + 1}`,
      short: `Invented ${idx + 1}`,
      context: `Invented context ${idx + 1}`,
    })),
  };
}

function makePlayer(pack: GamePack, name: string, rightPerStep: [number, number, number], entryId?: number) {
  const entry = emptyEntry(pack, name, entryId ? "server" : "here");
  if (entryId) entry.entryId = entryId;
  pack.cards.forEach((c, idx) => {
    const step = Math.floor(idx / 5);
    const offset = idx % 5;
    if (offset < rightPerStep[step]) {
      entry.guesses[idx] = fullGuess(c);
    } else if (c.kind === "side") {
      entry.guesses[idx] = fullGuess(c) === 1 ? 0 : 1;
    } else if (c.kind === "versus" || c.kind === "four" || c.kind === "leader") {
      entry.guesses[idx] = fullGuess(c) === 0 ? 1 : 0;
    } else if (c.kind === "chance") {
      entry.guesses[idx] = c.answer >= 50 ? 20 : 80;
    } else if (c.kind === "count") {
      entry.guesses[idx] = c.answer > 0 ? 0 : c.max;
    } else {
      entry.guesses[idx] = 0;
    }
  });
  entry.times = [12, 18, 25];
  return entry;
}

async function waitForCondition(fn: () => boolean, timeoutMs = 4000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (fn()) return;
    await act(async () => {
      await new Promise((r) => setTimeout(r, 15));
    });
  }
}

describe("#15642 Slice 1 + Call 310 + Call 312 item 1 — Daily results rebuild", () => {
  const origFetch = globalThis.fetch;
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.localStorage.setItem("bainluck_previouslySignedIn", "1");
    window.localStorage.setItem(
      "bainluck_backendAuth",
      JSON.stringify({ uid: "adm1", email: "adm@example.com", idToken: "adm-tok", expiresAt: Date.now() + 3600_000 }),
    );
    saveBetCheckAnswer("no");
    mockAuthState.user = null;
    mockAuthState.isAuthenticated = false;
    mockAuthState.getToken = jest.fn(async () => null);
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
  });

  it("computes deterministic Pure Luck beat probability, hour-only countdown, and whole-number averages", () => {
    const pack = makeInventedPack();
    const zeroBeat = pureLuckBeatChancePerHundred(pack, 225);
    expect(zeroBeat).toBe(0);
    const highLine = pureLuckBeatSentence(pack, 225);
    expect(highLine).toBe("Pure Luck beats 225 less than once in 100.");
    expect(findBannedCopy(highLine)).toEqual([]);

    const midBeat = pureLuckBeatChancePerHundred(pack, 90);
    expect(midBeat).toBeGreaterThanOrEqual(0);
    expect(midBeat).toBeLessThanOrEqual(100);
    const midLine = pureLuckBeatSentence(pack, 90);
    expect(midLine).toMatch(/^Pure Luck beats 90 (about \d+ times? in 100|less than once in 100)\.$/);
    expect(findBannedCopy(midLine)).toEqual([]);

    const hrsLine = hoursUntilNextDailyCards(new Date("2024-01-15T18:00:00Z")); // 10:00 AM PST -> 14h
    expect(hrsLine).toBe("New cards in 14 hours.");
    expect(hrsLine.toLowerCase()).not.toContain("pacific");
    expect(hrsLine.toLowerCase()).not.toContain("pst");
    expect(hrsLine.toLowerCase()).not.toContain("pdt");
    expect(findBannedCopy(hrsLine)).toEqual([]);

    expect(formatAverageScore(87.4)).toBe("87");
    expect(formatAverageScore(87.6)).toBe("88");
  });

  it("omits empty circle next to Tomorrow's game, on your phone when not tapped (Call 310 #2 + #15642 Slice 3)", async () => {
    await act(async () => {
      root?.render(
        <ComeBackAskCard
          done={false}
          onGetApp={() => {}}
          onEmailInstead={() => {}}
          onNoThanks={() => {}}
        />,
      );
    });
    expect(host.querySelector('[data-testid="come-back-get-app-mark"]')).toBeNull();
    expect(host.textContent).toContain("Tomorrow's game, on your phone.");
    expect(host.textContent).toContain("Get the app");
    expect(host.textContent).toContain("Email me instead");
    expect(host.textContent).toContain("No thanks");
  });

  it("orders Daily results with Send -> Your group (points in all 3 columns + small counts) -> folded details & whole-number topic averages (Call 310 #3, #4, #5 & Call 312 #1)", async () => {
    const pack = makeInventedPack();
    // Use stand-in Player 4821 as own local name to verify Call 312 #1 chart labeling as "You"
    const me = makePlayer(pack, "Player 4821", [4, 2, 5]);
    const maya = makePlayer(pack, "Maya", [3, 4, 2], 202);
    const myEasyPts = stepScore(pack, me, 0).points;
    const myMedPts = stepScore(pack, me, 1).points;
    const myHardPts = stepScore(pack, me, 2).points;
    const myTotal = totalPoints(pack, me);
    expect(myTotal).toBe(myEasyPts + myMedPts + myHardPts);

    saveGame({
      packId: pack.id,
      phase: "results",
      index: pack.cards.length - 1,
      turn: 0,
      here: [{ ...me, entryId: 101 }],
      link: [],
      groupCode: "grp1",
      joinedGroups: ["grp1"],
    });

    let adminHiddenFetched = false;
    // Partial overlap: group has Maya (202) and You (101); public board also has Devon (303) & Sam (404)
    globalThis.fetch = jest.fn(async (url: string | URL | Request) => {
      const s = String(url);
      if (s.includes("/api/guess/admin/hidden")) {
        adminHiddenFetched = true;
        return {
          ok: true,
          status: 200,
          json: async () => ({ authorized: true, entries: [] }),
        } as unknown as Response;
      }
      if (s.includes("/api/guess/groups/grp1")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            day: pack.id,
            edition_code: pack.code,
            group_code: "grp1",
            entries: [
              {
                entry_id: 101,
                nickname: "Player 4821",
                points: myTotal,
                answers: me.guesses,
                step_times: me.times,
              },
              {
                entry_id: 202,
                nickname: "Maya",
                points: totalPoints(pack, maya),
                answers: maya.guesses,
                step_times: maya.times,
              },
            ],
          }),
        } as unknown as Response;
      }
      if (s.includes("/api/guess/board")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            day: pack.id,
            edition_code: pack.code,
            steps: pack.steps.map((st) => ({ name: st.name })),
            total_count: 4,
            page: 1,
            page_size: 20,
            total_pages: 1,
            me: {
              entry_id: 101,
              rank: 2,
              nickname: "Quiet Otter",
              points: myTotal,
              step_points: [myEasyPts, myMedPts, myHardPts],
              step_labels: ["4 of 5", "2 of 5", String(myHardPts)],
              total_time_seconds: 55,
            },
            entries: [
              {
                entry_id: 303,
                rank: 1,
                nickname: "Cedar Wren",
                points: 200,
                step_points: [50, 75, 75],
                step_labels: ["5 of 5", "5 of 5", "75"],
                total_time_seconds: 40,
              },
              {
                entry_id: 101,
                rank: 2,
                nickname: "Quiet Otter",
                points: myTotal,
                step_points: [myEasyPts, myMedPts, myHardPts],
                step_labels: ["4 of 5", "2 of 5", String(myHardPts)],
                total_time_seconds: 55,
              },
              {
                entry_id: 202,
                rank: 3,
                nickname: "Maya",
                points: totalPoints(pack, maya),
                step_points: [30, 60, 40],
                step_labels: ["3 of 5", "4 of 5", "40"],
                total_time_seconds: 60,
              },
              {
                entry_id: 404,
                rank: 4,
                nickname: "Pine Heron",
                points: 45,
                step_points: [10, 15, 20],
                step_labels: ["1 of 5", "1 of 5", "20"],
                total_time_seconds: 70,
              },
            ],
          }),
        } as unknown as Response;
      }
      return { ok: true, status: 200, json: async () => ({}) } as unknown as Response;
    }) as typeof fetch;

    await act(async () => {
      root?.render(
        <ChanceGame pack={pack} initialGroupCode="grp1" isLegacyPack={false} isToday={true} />,
      );
    });
    await waitForCondition(
      () =>
        adminHiddenFetched &&
        host.querySelector('[data-testid="group-row-menu-202"]') !== null &&
        host.querySelector('[data-testid="everyone-today-link"]') !== null &&
        host.textContent?.includes("More details") === true,
    );
    await waitForCondition(() => false, 40);

    // 1. Order check: winner -> daily-next-cards-note -> share -> step-table -> everyone-today-link -> results-more-ways -> fun-vote -> results-more-details
    const shareEl = host.querySelector('[data-testid="share"]')!;
    const stepTableEl = host.querySelector('[data-testid="step-table"]')!;
    const dayLinkEl = host.querySelector('[data-testid="everyone-today-link"]')!;
    const detailsEl = host.querySelector<HTMLDetailsElement>('[data-testid="results-more-details"]')!;
    expect(shareEl).not.toBeNull();
    expect(stepTableEl).not.toBeNull();
    expect(dayLinkEl.textContent).toBe("2nd of 4 today · See board");
    expect(detailsEl.open).toBe(false);
    expect(Boolean(shareEl.compareDocumentPosition(stepTableEl) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
    expect(Boolean(stepTableEl.compareDocumentPosition(dayLinkEl) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
    expect(Boolean(dayLinkEl.compareDocumentPosition(detailsEl) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);

    // Next cards line uses hour count, no time zone
    const nextNote = host.querySelector('[data-testid="daily-next-cards-note"]')?.textContent ?? "";
    expect(nextNote).toMatch(/^New cards in \d+ hours?\.$/);
    expect(nextNote.toLowerCase()).not.toContain("pacific");

    // 2. Your group table heading & 3-column points + small counts
    expect(stepTableEl.querySelector("th")?.textContent).toBe("Your group");
    const myRow = stepTableEl.querySelector('[data-testid="step-table-row-me"]')!;
    expect(myRow.textContent).toContain("You");
    expect(myRow.textContent).not.toContain("Player 4821");
    expect(myRow.textContent).toContain("4 of 5");
    expect(myRow.textContent).toContain("2 of 5");
    expect(myRow.textContent).toContain(String(myEasyPts));
    expect(myRow.textContent).toContain(String(myMedPts));
    expect(myRow.textContent).toContain(String(myHardPts));
    expect(myRow.textContent).toContain(String(myTotal));

    // 3. Call 310 item 5: Report and Hide hidden behind one compact row menu in Your group
    expect(host.querySelector('[data-testid="group-report-202"]')).toBeNull();
    expect(host.querySelector('[data-testid="group-hide-202"]')).toBeNull();
    const grpMenuBtn = host.querySelector<HTMLButtonElement>('[data-testid="group-row-menu-202"]')!;
    expect(grpMenuBtn).not.toBeNull();
    await act(async () => {
      grpMenuBtn.click();
    });
    expect(host.querySelector('[data-testid="group-report-202"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="group-hide-202"]')).not.toBeNull();

    // 4. Call 312 item 1: stand-in "Player 4821" never labels the player's line on either chart
    const figures = Array.from(detailsEl.querySelectorAll("figure"));
    expect(figures).toHaveLength(2);
    for (const fig of figures) {
      expect(fig.textContent).not.toContain("Player 4821");
      expect(fig.textContent).toContain("You");
    }

    // 5. Folded details: topic-wins uses whole numbers only ("a card" with no decimal)
    const topicWinsText = host.querySelector('[data-testid="topic-wins"]')?.textContent ?? "";
    expect(topicWinsText).toMatch(/\d+ a card/);
    expect(topicWinsText).not.toMatch(/\d+\.\d+ a card/);

    // 6. Partial overlap: clicking "2nd of 4 today · See board" opens Everyone today inline above the fold (More details stays folded)
    await act(async () => {
      (dayLinkEl as HTMLButtonElement).click();
    });
    expect(detailsEl.open).toBe(false);
    expect(dayLinkEl.textContent).toBe("2nd of 4 today · Hide board");
    const publicBoardEl = host.querySelector('[data-testid="public-board"]')!;
    expect(Boolean(dayLinkEl.compareDocumentPosition(publicBoardEl) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
    expect(Boolean(publicBoardEl.compareDocumentPosition(detailsEl) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
    expect(publicBoardEl.querySelector("h3")?.textContent).toBe("Everyone today");
    expect(publicBoardEl.querySelector('[data-testid="public-board-group-tag-101"]')?.textContent).toBe("your group");
    expect(publicBoardEl.querySelector('[data-testid="public-board-group-tag-202"]')?.textContent).toBe("your group");
    expect(publicBoardEl.querySelector('[data-testid="public-board-group-tag-303"]')).toBeNull();
    expect(publicBoardEl.querySelector('[data-testid="public-board-group-tag-404"]')).toBeNull();
    // Row menu hides Report & Hide on Everyone today too
    expect(host.querySelector('[data-testid="public-report-303"]')).toBeNull();
    expect(host.querySelector('[data-testid="public-hide-303"]')).toBeNull();
    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="public-row-menu-303"]')?.click();
    });
    expect(host.querySelector('[data-testid="public-report-303"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="public-hide-303"]')).not.toBeNull();
  });

  it("hides Everyone today and shows 'You are 2nd of 3 today.' on full overlap (Call 310 #1)", async () => {
    const pack = makeInventedPack();
    const me = makePlayer(pack, "You", [3, 3, 3]);
    const maya = makePlayer(pack, "Maya", [4, 4, 4], 202);
    const sam = makePlayer(pack, "Sam", [1, 1, 1], 203);

    saveGame({
      packId: pack.id,
      phase: "results",
      index: pack.cards.length - 1,
      turn: 0,
      here: [{ ...me, entryId: 101 }],
      link: [],
      groupCode: "grp1",
      joinedGroups: ["grp1"],
    });

    globalThis.fetch = jest.fn(async (url: string | URL | Request) => {
      const s = String(url);
      if (s.includes("/api/guess/admin/hidden")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ authorized: true, entries: [] }),
        } as unknown as Response;
      }
      if (s.includes("/api/guess/groups/grp1")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            day: pack.id,
            edition_code: pack.code,
            group_code: "grp1",
            entries: [
              { entry_id: 202, nickname: "Maya", points: totalPoints(pack, maya), answers: maya.guesses, step_times: maya.times },
              { entry_id: 101, nickname: "Quiet Otter", points: totalPoints(pack, me), answers: me.guesses, step_times: me.times },
              { entry_id: 203, nickname: "Sam", points: totalPoints(pack, sam), answers: sam.guesses, step_times: sam.times },
            ],
          }),
        } as unknown as Response;
      }
      if (s.includes("/api/guess/board")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            day: pack.id,
            edition_code: pack.code,
            steps: pack.steps.map((st) => ({ name: st.name })),
            total_count: 3,
            page: 1,
            page_size: 20,
            total_pages: 1,
            me: { entry_id: 101, rank: 2, nickname: "Quiet Otter", points: totalPoints(pack, me), step_points: [30, 45, 60], step_labels: ["3 of 5", "3 of 5", "60"], total_time_seconds: 55 },
            entries: [
              { entry_id: 202, rank: 1, nickname: "Maya", points: totalPoints(pack, maya), step_points: [40, 60, 80], step_labels: ["4 of 5", "4 of 5", "80"], total_time_seconds: 40 },
              { entry_id: 101, rank: 2, nickname: "Quiet Otter", points: totalPoints(pack, me), step_points: [30, 45, 60], step_labels: ["3 of 5", "3 of 5", "60"], total_time_seconds: 55 },
              { entry_id: 203, rank: 3, nickname: "Sam", points: totalPoints(pack, sam), step_points: [10, 15, 20], step_labels: ["1 of 5", "1 of 5", "20"], total_time_seconds: 60 },
            ],
          }),
        } as unknown as Response;
      }
      return { ok: true, status: 200, json: async () => ({}) } as unknown as Response;
    }) as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={pack} initialGroupCode="grp1" isLegacyPack={false} isToday={true} />);
    });
    await waitForCondition(() => host.querySelector('[data-testid="group-day-rank-line"]') !== null);

    expect(host.querySelector('[data-testid="public-board"]')).toBeNull();
    expect(host.querySelector('[data-testid="everyone-today-link"]')).toBeNull();
    expect(host.querySelector('[data-testid="group-day-rank-line"]')?.textContent).toBe("You are 2nd of 3 today.");
  });

  it("shows Everyone today with no 'your group' tags when no group rows overlap the day's board (Call 310 #1)", async () => {
    const pack = makeInventedPack();
    const me = makePlayer(pack, "You", [3, 3, 3]);
    saveGame({
      packId: pack.id,
      phase: "results",
      index: pack.cards.length - 1,
      turn: 0,
      here: [me],
      link: [],
      groupCode: null,
    });

    globalThis.fetch = jest.fn(async (url: string | URL | Request) => {
      const s = String(url);
      if (s.includes("/api/guess/board")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            day: pack.id,
            edition_code: pack.code,
            steps: pack.steps.map((st) => ({ name: st.name })),
            total_count: 2,
            page: 1,
            page_size: 20,
            total_pages: 1,
            me: null,
            entries: [
              { entry_id: 501, rank: 1, nickname: "Cedar Wren", points: 180, step_points: [50, 60, 70], step_labels: ["5 of 5", "4 of 5", "70"], total_time_seconds: 35 },
              { entry_id: 502, rank: 2, nickname: "Amber Finch", points: 120, step_points: [30, 45, 45], step_labels: ["3 of 5", "3 of 5", "45"], total_time_seconds: 50 },
            ],
          }),
        } as unknown as Response;
      }
      return { ok: true, status: 200, json: async () => ({}) } as unknown as Response;
    }) as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={pack} isLegacyPack={false} isToday={true} />);
    });
    await waitForCondition(() => host.querySelector('[data-testid="public-board"]') !== null);

    const publicBoard = host.querySelector('[data-testid="public-board"]')!;
    expect(publicBoard).not.toBeNull();
    expect(publicBoard.querySelector('[data-testid^="public-board-group-tag-"]')).toBeNull();
  });

  it("Call 313: keeps group winner headline unchanged when the day's board answers, names stranger Player 4821, holds day-rank-slot, and shows first-to-play line", async () => {
    const pack = makeInventedPack();
    const me = makePlayer(pack, "You", [3, 3, 3]);
    const devon = makePlayer(pack, "Devon", [1, 1, 1], 203);
    const friend = makePlayer(pack, "Player 4821", [5, 5, 5], 202);
    saveGame({
      packId: pack.id,
      phase: "results",
      index: pack.cards.length - 1,
      turn: 0,
      here: [{ ...me, entryId: 101 }],
      link: [],
      groupCode: "grp1",
      joinedGroups: ["grp1"],
      boardNickname: "Player 7711",
      boardEntryId: 101,
    });

    let resolveBoard!: (res: Response) => void;
    const boardPromise = new Promise<Response>((r) => {
      resolveBoard = r;
    });

    globalThis.fetch = jest.fn(async (url: string | URL | Request) => {
      const s = String(url);
      if (s.includes("/api/guess/board")) {
        return boardPromise;
      }
      if (s.includes("/api/guess/groups/grp1")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            day: pack.id,
            edition_code: pack.code,
            group_code: "grp1",
            entries: [
              { entry_id: 202, nickname: "Player 4821", points: totalPoints(pack, friend), answers: friend.guesses, step_times: friend.times },
              { entry_id: 101, nickname: "Player 7711", points: totalPoints(pack, me), answers: me.guesses, step_times: me.times },
              { entry_id: 203, nickname: "Devon", points: totalPoints(pack, devon), answers: devon.guesses, step_times: devon.times },
            ],
          }),
        } as unknown as Response;
      }
      return { ok: true, status: 200, json: async () => ({}) } as unknown as Response;
    }) as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={pack} initialGroupCode="grp1" isLegacyPack={false} isToday={true} />);
    });
    await waitForCondition(() => (host.querySelector('[data-testid="step-table"]')?.textContent ?? "").includes("Player 4821"));

    // Before day's board answers: friend Player 4821 won your group, and day-rank-slot holds its 44px row.
    const headlineEl = host.querySelector('[data-testid="winner"]') as HTMLElement;
    const beforeText = headlineEl.textContent;
    const beforeHeight = headlineEl.getBoundingClientRect().height;
    expect(beforeText).toBe("Player 4821 won your group.");
    const slotEl = host.querySelector('[data-testid="day-rank-slot"]') as HTMLElement;
    expect(slotEl).not.toBeNull();
    expect(slotEl.className).toContain("min-h-[44px]");
    expect(host.querySelector('[data-testid="step-table-row-me"]')?.textContent).toContain("You");
    expect(host.querySelector('[data-testid="step-table-row-me"]')?.textContent).not.toContain("Player 7711");

    // Resolve day's board with reader as the sole player (or with higher-scoring stranger) -> headline text and height unchanged
    resolveBoard({
      ok: true,
      status: 200,
      json: async () => ({
        day: pack.id,
        edition_code: pack.code,
        steps: pack.steps.map((st) => ({ name: st.name })),
        total_count: 1,
        page: 1,
        page_size: 20,
        total_pages: 1,
        me: {
          entry_id: 101,
          rank: 1,
          nickname: "Player 4821",
          points: totalPoints(pack, me),
          step_points: [30, 45, 60],
          step_labels: ["3 of 5", "3 of 5", "60"],
          total_time_seconds: 55,
        },
        entries: [
          {
            entry_id: 101,
            rank: 1,
            nickname: "Player 4821",
            points: totalPoints(pack, me),
            step_points: [30, 45, 60],
            step_labels: ["3 of 5", "3 of 5", "60"],
            total_time_seconds: 55,
          },
        ],
      }),
    } as unknown as Response);

    await waitForCondition(() => host.querySelector('[data-testid="first-to-play-today"]') !== null);
    expect(host.querySelector('[data-testid="winner"]')?.textContent).toBe(beforeText);
    expect((host.querySelector('[data-testid="winner"]') as HTMLElement).getBoundingClientRect().height).toBe(beforeHeight);
    expect(host.querySelector('[data-testid="first-to-play-today"]')?.textContent).toBe("You are the first to play today.");
    expect(host.querySelector('[data-testid="everyone-today-link"]')).toBeNull();
  });

  it("keeps 'You won your group.' even when a stranger on the day's board scored more (Call 313)", async () => {
    const pack = makeInventedPack();
    const me = makePlayer(pack, "You", [4, 4, 4]);
    const sam = makePlayer(pack, "Sam", [1, 1, 1], 203);
    saveGame({
      packId: pack.id,
      phase: "results",
      index: pack.cards.length - 1,
      turn: 0,
      here: [{ ...me, entryId: 101 }, sam],
      link: [],
      groupCode: "grp1",
      joinedGroups: ["grp1"],
      boardNickname: "Player 4821",
      boardEntryId: 101,
    });

    globalThis.fetch = jest.fn(async (url: string | URL | Request) => {
      const s = String(url);
      if (s.includes("/api/guess/board")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            day: pack.id,
            edition_code: pack.code,
            steps: pack.steps.map((st) => ({ name: st.name })),
            total_count: 5,
            page: 1,
            page_size: 20,
            total_pages: 1,
            me: {
              entry_id: 101,
              rank: 2,
              nickname: "Player 4821",
              points: totalPoints(pack, me),
              step_points: [40, 60, 80],
              step_labels: ["4 of 5", "4 of 5", "80"],
              total_time_seconds: 50,
            },
            entries: [
              { entry_id: 909, rank: 1, nickname: "Cedar Wren", points: 225, step_points: [50, 75, 100], step_labels: ["5 of 5", "5 of 5", "100"], total_time_seconds: 30 },
              { entry_id: 101, rank: 2, nickname: "Player 4821", points: totalPoints(pack, me), step_points: [40, 60, 80], step_labels: ["4 of 5", "4 of 5", "80"], total_time_seconds: 50 },
            ],
          }),
        } as unknown as Response;
      }
      return { ok: true, status: 200, json: async () => ({}) } as unknown as Response;
    }) as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={pack} initialGroupCode="grp1" isLegacyPack={false} isToday={true} />);
    });
    await waitForCondition(() => host.querySelector('[data-testid="everyone-today-link"]') !== null);

    expect(host.querySelector('[data-testid="winner"]')?.textContent).toBe("You won your group.");
    expect(host.querySelector('[data-testid="everyone-today-link"]')?.textContent).toBe("2nd of 5 today · See board");
  });

  it("shows working See board button when unmatched viewer sees 2 scores both in group", async () => {
    const pack = makeInventedPack();
    const me = makePlayer(pack, "You", [4, 4, 4]);
    saveGame({
      packId: pack.id,
      phase: "results",
      index: pack.cards.length - 1,
      turn: 0,
      here: [me],
      link: [],
      groupCode: "grpUnmatched",
      joinedGroups: ["grpUnmatched"],
    });

    globalThis.fetch = jest.fn(async (url: string | URL | Request) => {
      const s = String(url);
      if (s.includes("/api/guess/groups/")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            day: pack.id,
            edition_code: pack.code,
            group_code: "grpUnmatched",
            entries: [
              { entry_id: 401, nickname: "Mara", points: 170, step_points: [40, 50, 80], step_labels: ["4 of 5", "4 of 5", "80"], total_time_seconds: 30 },
              { entry_id: 402, nickname: "Devon", points: 150, step_points: [30, 50, 70], step_labels: ["3 of 5", "4 of 5", "70"], total_time_seconds: 35 },
            ],
          }),
        } as unknown as Response;
      }
      if (s.includes("/api/guess/board")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            day: pack.id,
            edition_code: pack.code,
            steps: pack.steps.map((st) => ({ name: st.name })),
            total_count: 2,
            page: 1,
            page_size: 20,
            total_pages: 1,
            me: null,
            entries: [
              { entry_id: 401, rank: 1, nickname: "Mara", points: 170, step_points: [40, 50, 80], step_labels: ["4 of 5", "4 of 5", "80"], total_time_seconds: 30 },
              { entry_id: 402, rank: 2, nickname: "Devon", points: 150, step_points: [30, 50, 70], step_labels: ["3 of 5", "4 of 5", "70"], total_time_seconds: 35 },
            ],
          }),
        } as unknown as Response;
      }
      return { ok: true, status: 200, json: async () => ({}) } as unknown as Response;
    }) as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={pack} initialGroupCode="grpUnmatched" isLegacyPack={false} isToday={true} />);
    });
    await waitForCondition(() => host.querySelector('[data-testid="everyone-today-link"]') !== null);

    const btn = host.querySelector<HTMLButtonElement>('[data-testid="everyone-today-link"]')!;
    expect(btn.textContent).toBe("See all 2 today · See board");
    await act(async () => {
      btn.click();
    });
    expect(btn.textContent).toBe("See all 2 today · Hide board");
    expect(host.querySelector('[data-testid="public-board"]')).not.toBeNull();
  });

  // One limit for each case. The three shared one, and together they are slow on a busy machine.
  it.each(["open", "taken", "race409"] as const)(
    "posts clean first name for signed-in solo player and falls back to Player NNNN when taken (%s)",
    async (mode) => {
      const pack = makeInventedPack();
      const me = makePlayer(pack, "You", [4, 4, 4]);
      mockAuthState.isAuthenticated = true;
      mockAuthState.user = { uid: "u-signed-16750", displayName: "Jordan Lee" };

      try {
        const code = mode === "open" ? "grpOpen1" : mode === "taken" ? "grpTaken1" : "grpRace1";
        const boardHasJordan = mode === "taken";
        const rejectJordan409 = mode === "taken" || mode === "race409";
        localStorage.clear();
        saveBetCheckAnswer("no");
        saveGame({
          packId: pack.id,
          phase: "results",
          index: pack.cards.length - 1,
          turn: 0,
          here: [me],
          link: [],
          groupCode: code,
          joinedGroups: [],
        });

        const postedNicknames: string[] = [];
        let groupGetResolved = false;
        globalThis.fetch = jest.fn(async (url: string | URL | Request, init?: RequestInit) => {
          const s = String(url);
          const method = (init?.method ?? "GET").toUpperCase();
          if (s.includes("/entries") && method === "POST") {
            const body = JSON.parse(String(init?.body ?? "{}"));
            postedNicknames.push(body.nickname);
            if (rejectJordan409 && String(body.nickname).toLowerCase() === "jordan") {
              return {
                ok: false,
                status: 409,
                json: async () => ({ detail: "That name is already on this board." }),
              } as unknown as Response;
            }
            return {
              ok: true,
              status: 200,
              json: async () => ({
                day: pack.id,
                edition_code: pack.code,
                group_code: code,
                entry_id: 701,
                entry_key: "k-701",
                entries: [
                  ...(rejectJordan409 ? [{ entry_id: 700, nickname: "Jordan", answers: pack.cards.map(() => 0), step_times: pack.steps.map(() => 5), points: 100, step_points: [20, 30, 50], step_labels: ["2 of 5", "2 of 5", "50"], total_time_seconds: 20 }] : []),
                  { entry_id: 701, nickname: body.nickname, answers: body.answers, step_times: body.step_times, points: totalPoints(pack, me), step_points: [40, 60, 80], step_labels: ["4 of 5", "4 of 5", "80"], total_time_seconds: 40 },
                ],
              }),
            } as unknown as Response;
          }
          if (s.includes("/api/guess/groups/")) {
            groupGetResolved = true;
            return {
              ok: true,
              status: 200,
              json: async () => ({
                day: pack.id,
                edition_code: pack.code,
                group_code: code,
                entries: boardHasJordan
                  ? [{ entry_id: 700, nickname: "Jordan", answers: pack.cards.map(() => 0), step_times: pack.steps.map(() => 5), points: 100, step_points: [20, 30, 50], step_labels: ["2 of 5", "2 of 5", "50"], total_time_seconds: 20 }]
                  : [],
              }),
            } as unknown as Response;
          }
          return { ok: true, status: 200, json: async () => ({ day: pack.id, total_count: 0, entries: [] }) } as unknown as Response;
        }) as typeof fetch;

        const iterHost = document.createElement("div");
        document.body.appendChild(iterHost);
        const iterRoot = createRoot(iterHost);
        try {
          await act(async () => {
            iterRoot.render(<ChanceGame pack={pack} initialGroupCode={code} isLegacyPack={false} isToday={true} />);
          });
          await waitForCondition(
            () =>
              groupGetResolved &&
              (!boardHasJordan ||
                Boolean(
                  iterHost.querySelector('[data-testid="board"]')?.textContent?.includes("Jordan") ||
                    iterHost.querySelector('[data-testid="step-table"]')?.textContent?.includes("Jordan"),
                )) &&
              (postedNicknames.length > 0 || iterHost.querySelector('[data-testid="add-my-game-btn"]') !== null),
          );
          if (postedNicknames.length === 0) {
            const addBtn = iterHost.querySelector<HTMLButtonElement>('[data-testid="add-my-game-btn"]');
            if (addBtn) {
              await act(async () => {
                addBtn.click();
              });
            }
          }
          await waitForCondition(() =>
            mode === "race409"
              ? postedNicknames.length >= 2
              : postedNicknames.length >= 1,
          );

          const finalNickname = postedNicknames[postedNicknames.length - 1];
          if (mode === "open") {
            expect(postedNicknames).toEqual(["Jordan"]);
          } else if (mode === "taken") {
            expect(postedNicknames).toHaveLength(1);
            expect(finalNickname).toMatch(/^Player \d{4}$/);
          } else {
            expect(postedNicknames[0]).toBe("Jordan");
            expect(finalNickname).toMatch(/^Player \d{4}$/);
          }
        } finally {
          await act(async () => {
            iterRoot.unmount();
          });
          iterHost.remove();
        }
      } finally {
        mockAuthState.isAuthenticated = false;
        mockAuthState.user = null;
      }
    },
    15000,
  );

  it.each([
    { label: "curly apostrophe", displayName: "O\u2019Connor Lee", expected: "O'Connor" },
    { label: "straight apostrophe control", displayName: "O'Connor Lee", expected: "O'Connor" },
    { label: "decomposed accent", displayName: "Jose\u0301 Garcia", expected: "Jos\u00e9" },
    { label: "composed accent control", displayName: "Jos\u00e9 Garcia", expected: "Jos\u00e9" },
  ])("normalizes signed-in first name before validation ($label)", async ({ displayName, expected }) => {
    const pack = makeInventedPack();
    const me = makePlayer(pack, "You", [4, 4, 4]);
    mockAuthState.isAuthenticated = true;
    mockAuthState.user = { uid: "u-norm-16750", displayName };

    const code = "grpNorm1";
    localStorage.clear();
    saveBetCheckAnswer("no");
    saveGame({
      packId: pack.id,
      phase: "results",
      index: pack.cards.length - 1,
      turn: 0,
      here: [me],
      link: [],
      groupCode: code,
      joinedGroups: [],
    });

    const postedNicknames: string[] = [];
    let groupGetResolved = false;
    globalThis.fetch = jest.fn(async (url: string | URL | Request, init?: RequestInit) => {
      const s = String(url);
      const method = (init?.method ?? "GET").toUpperCase();
      if (s.includes("/entries") && method === "POST") {
        const body = JSON.parse(String(init?.body ?? "{}"));
        postedNicknames.push(body.nickname);
        return {
          ok: true,
          status: 200,
          json: async () => ({
            day: pack.id,
            edition_code: pack.code,
            group_code: code,
            entry_id: 711,
            entry_key: "k-711",
            entries: [
              { entry_id: 711, nickname: body.nickname, answers: body.answers, step_times: body.step_times, points: totalPoints(pack, me), step_points: [40, 60, 80], step_labels: ["4 of 5", "4 of 5", "80"], total_time_seconds: 40 },
            ],
          }),
        } as unknown as Response;
      }
      if (s.includes("/api/guess/groups/")) {
        groupGetResolved = true;
        return {
          ok: true,
          status: 200,
          json: async () => ({ day: pack.id, edition_code: pack.code, group_code: code, entries: [] }),
        } as unknown as Response;
      }
      return { ok: true, status: 200, json: async () => ({ day: pack.id, total_count: 0, entries: [] }) } as unknown as Response;
    }) as typeof fetch;

    const iterHost = document.createElement("div");
    document.body.appendChild(iterHost);
    const iterRoot = createRoot(iterHost);
    try {
      await act(async () => {
        iterRoot.render(<ChanceGame pack={pack} initialGroupCode={code} isLegacyPack={false} isToday={true} />);
      });
      await waitForCondition(
        () => groupGetResolved && (postedNicknames.length > 0 || iterHost.querySelector('[data-testid="add-my-game-btn"]') !== null),
      );
      if (postedNicknames.length === 0) {
        const addBtn = iterHost.querySelector<HTMLButtonElement>('[data-testid="add-my-game-btn"]');
        if (addBtn) {
          await act(async () => {
            addBtn.click();
          });
        }
      }
      await waitForCondition(() => postedNicknames.length >= 1);
      expect(postedNicknames).toEqual([expected]);
    } finally {
      await act(async () => {
        iterRoot.unmount();
      });
      iterHost.remove();
      mockAuthState.isAuthenticated = false;
      mockAuthState.user = null;
    }
  }, 15000);
});
