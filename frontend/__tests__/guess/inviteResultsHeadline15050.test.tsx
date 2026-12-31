/** @jest-environment jsdom */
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

import ChanceGame from "@/app/guess/ChanceGame";
import { coinEntry, emptyEntry, fullGuess, packMax, totalPoints } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { encodeGroup } from "@/lib/guess/link";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";

// On a loaded hosted machine these tests need longer than jest's own 5 seconds (#14722).
jest.setTimeout(30_000);

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushUi() {
  for (let i = 0; i < 6; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

function makePlayerScore(name: string, from: "here" | "link", correctCount: number) {
  const entry = emptyEntry(GUESS_PACK, name, from);
  GUESS_PACK.cards.forEach((card, idx) => {
    if (idx < correctCount) {
      entry.guesses[idx] = fullGuess(card);
    } else if (card.kind === "side") {
      entry.guesses[idx] = card.answer >= 50 ? 0 : 1;
    } else if (card.kind === "versus" || card.kind === "four" || card.kind === "leader") {
      entry.guesses[idx] = 0;
      if (fullGuess(card) === 0) entry.guesses[idx] = 1;
    } else {
      entry.guesses[idx] = Math.max(0, Math.min(100, (card as { answer: number }).answer > 50 ? 0 : 100));
    }
  });
  return entry;
}

describe("#15050 invite arrival results headline and Back tomorrow placement", () => {
  const origFetch = globalThis.fetch;
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    window.localStorage.clear();
    saveBetCheckAnswer("no");
    window.history.replaceState(null, "", "/guess");
    host = document.createElement("div");
    document.body.appendChild(host);
    globalThis.fetch = jest.fn(async (url: string | URL | Request) => {
      const s = String(url);
      if (s.includes("/api/guess/board")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            day: GUESS_PACK.id,
            edition_code: GUESS_PACK.code,
            steps: GUESS_PACK.steps.map((st) => ({ name: st.name })),
            total_count: 1,
            page: 1,
            page_size: 20,
            total_pages: 1,
            // Leader ahead on board (> any local score) so boardLeaderAhead is true
            entries: [{ entry_id: 901, rank: 1, nickname: "Cedar Wren", points: 999, step_points: [333, 333, 333], step_labels: ["5/5", "5/5", "333"], total_time_seconds: 10 }],
            me: null,
          }),
        } as unknown as Response;
      }
      if (s.includes("/api/guess/return-forecast-config")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ pct: 62, basis: "From returning players." }),
        } as unknown as Response;
      }
      return { ok: true, status: 200, json: async () => ({}) } as unknown as Response;
    }) as typeof fetch;
  });

  afterEach(() => {
    if (root) {
      act(() => {
        root?.unmount();
      });
      root = null;
    }
    host.remove();
    globalThis.fetch = origFetch;
  });

  it("shows invite headline vs sender and Pure Luck even when sender/board is ahead, tied, or behind", async () => {
    const coinTotal = totalPoints(GUESS_PACK, coinEntry(GUESS_PACK));
    const cases: Array<{ meCorrect: number; senderCorrect: number; relation: "ahead" | "tied" | "behind" }> = [
      { meCorrect: 2, senderCorrect: 14, relation: "ahead" },
      { meCorrect: 6, senderCorrect: 6, relation: "tied" },
      { meCorrect: 14, senderCorrect: 2, relation: "behind" },
    ];

    root = createRoot(host);
    for (const c of cases) {
      const me = makePlayerScore("You", "here", c.meCorrect);
      const maya = makePlayerScore("Maya", "link", c.senderCorrect);
      const myTotal = totalPoints(GUESS_PACK, me);
      const mayaTotal = totalPoints(GUESS_PACK, maya);

      window.history.replaceState(null, "", `/guess#${encodeGroup(GUESS_PACK, [maya])}`);
      saveGame({
        packId: GUESS_PACK.id,
        phase: "results",
        index: GUESS_PACK.cards.length - 1,
        turn: 0,
        here: [me],
        link: [maya],
      });

      await act(async () => {
        root!.render(<ChanceGame key={c.relation} pack={GUESS_PACK} isLegacyPack={false} isToday={true} />);
      });
      await flushUi();

      const winnerEl = host.querySelector('[data-testid="winner"]');
      const totalsEl = host.querySelector('[data-testid="results-totals-line"]');
      expect(winnerEl).not.toBeNull();
      expect(totalsEl).not.toBeNull();
      expect(totalsEl?.textContent).toMatch(/^Pure Luck beats \d+ (about \d+ times? in 100|less than once in 100)\.$/);

      if (c.relation === "ahead") {
        expect(winnerEl?.textContent).toBe(`Maya beat you, ${mayaTotal} to ${myTotal}.`);
        expect(winnerEl?.parentElement?.textContent).not.toContain("🪙");
      } else if (c.relation === "tied") {
        expect(winnerEl?.textContent).toBe(`You and Maya tied at ${myTotal}.`);
      } else {
        expect(winnerEl?.textContent).toBe(`You beat Maya, ${myTotal} to ${mayaTotal}.`);
      }

      // #15642 Slice 1 order: Your group precedes ReturnForecastCard, which precedes folded Everyone today.
      const resultsEl = host.querySelector('[data-testid="results"]')!;
      const boardEl = host.querySelector('[data-testid="public-board"]')!;
      const returnCard =
        host.querySelector('[data-testid="return-forecast-card"]') ??
        host.querySelector('[data-testid="return-self-forecast"]')!;
      expect(returnCard).not.toBeNull();
      const stepTableEl = host.querySelector('[data-testid="step-table"]')!;
      expect(stepTableEl).not.toBeNull();
      expect(Boolean(winnerEl!.compareDocumentPosition(totalsEl!) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
      expect(Boolean(totalsEl!.compareDocumentPosition(stepTableEl) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
      expect(Boolean(stepTableEl.compareDocumentPosition(returnCard) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
      expect(Boolean(returnCard.compareDocumentPosition(boardEl) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
      expect(Boolean(resultsEl)).toBe(true);
    }
  });

  it("keeps solo Pure Luck heading unchanged when a higher public board score loads (Call 297)", async () => {
    const me = makePlayerScore("You", "here", 14);
    const myTotal = totalPoints(GUESS_PACK, me);
    const coinTotal = totalPoints(GUESS_PACK, coinEntry(GUESS_PACK));
    saveGame({
      packId: GUESS_PACK.id,
      phase: "results",
      index: GUESS_PACK.cards.length - 1,
      turn: 0,
      here: [me],
      link: [],
    });

    root = createRoot(host);
    await act(async () => {
      root!.render(<ChanceGame pack={GUESS_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();

    expect(host.querySelector('[data-testid="winner"]')?.textContent).toBe("You beat Pure Luck.");
    expect(host.querySelector('[data-testid="results-totals-line"]')?.textContent).toBe(
      `You ${myTotal} of ${packMax(GUESS_PACK)}, Pure Luck ${coinTotal}. You beat Pure Luck by ${myTotal - coinTotal}.`,
    );
    const boardEl = host.querySelector('[data-testid="public-board"]')!;
    const returnCard =
      host.querySelector('[data-testid="return-forecast-card"]') ??
      host.querySelector('[data-testid="return-self-forecast"]')!;
    // Beat 3 (solo parity): inline public board sits above return-forecast card, rendered once.
    expect(host.querySelectorAll('[data-testid="public-board"]')).toHaveLength(1);
    expect(Boolean(boardEl.compareDocumentPosition(returnCard) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
  });

  it("keeps 'You won your group.' when a multi-player game ends with You as the sole winner", async () => {
    const me = makePlayerScore("You", "here", 14);
    const friend = makePlayerScore("Maya", "here", 2);
    const baseFetch = globalThis.fetch;
    globalThis.fetch = jest.fn(async (url: string | URL | Request, init?: RequestInit) => {
      const s = String(url);
      if (s.includes("/api/guess/board")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            day: GUESS_PACK.id,
            edition_code: GUESS_PACK.code,
            steps: GUESS_PACK.steps.map((st) => ({ name: st.name })),
            total_count: 0,
            page: 1,
            page_size: 20,
            total_pages: 1,
            entries: [],
            me: null,
          }),
        } as unknown as Response;
      }
      return baseFetch(url, init);
    }) as typeof fetch;
    saveGame({
      packId: GUESS_PACK.id,
      phase: "results",
      index: GUESS_PACK.cards.length - 1,
      turn: 0,
      here: [me, friend],
      link: [],
    });

    root = createRoot(host);
    await act(async () => {
      root!.render(<ChanceGame pack={GUESS_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();

    expect(host.querySelector('[data-testid="winner"]')?.textContent).toBe("You won your group.");
  });

  it("picks the actual invite sender when stored group entries exist and ignores non-invite stored entries", async () => {
    const me = makePlayerScore("You", "here", 10);
    const maya = makePlayerScore("Maya", "link", 14);
    const cedar = makePlayerScore("Cedar Wren", "here", 2);
    const myTotal = totalPoints(GUESS_PACK, me);
    const mayaTotal = totalPoints(GUESS_PACK, maya);
    const baseFetch = globalThis.fetch;

    globalThis.fetch = jest.fn(async (url: string | URL | Request, init?: RequestInit) => {
      const s = String(url);
      if (s.includes("/api/guess/groups/testgroup24")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            group_code: "testgroup24",
            day: GUESS_PACK.id,
            edition_code: GUESS_PACK.code,
            entries: [
              { entry_id: 101, nickname: "Cedar Wren", answers: cedar.guesses.map((g) => g ?? 0), step_times: [10, 10, 10], updated_at: "2025-11-15T18:00:00Z" },
              { entry_id: 102, nickname: "Maya", answers: maya.guesses.map((g) => g ?? 0), step_times: [10, 10, 10], updated_at: "2025-11-15T18:01:00Z" },
              { entry_id: 103, nickname: "You", answers: me.guesses.map((g) => g ?? 0), step_times: [10, 10, 10], updated_at: "2025-11-15T18:02:00Z" },
            ],
          }),
        } as unknown as Response;
      }
      return baseFetch(url, init);
    }) as typeof fetch;

    root = createRoot(host);

    // 1. Stored group entry + #g= link from Maya -> names Maya, not Cedar Wren
    window.history.replaceState(null, "", `/guess?group=testgroup24#${encodeGroup(GUESS_PACK, [maya])}`);
    saveGame({
      packId: GUESS_PACK.id,
      groupCode: "testgroup24",
      joinedGroups: ["testgroup24"],
      boardNickname: "You",
      boardEntryId: 103,
      phase: "results",
      index: GUESS_PACK.cards.length - 1,
      turn: 0,
      here: [me],
      link: [maya],
    });
    await act(async () => {
      root!.render(<ChanceGame key="stored-with-hash-link" pack={GUESS_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();
    expect(host.querySelector('[data-testid="winner"]')?.textContent).toBe(`Maya beat you, ${mayaTotal} to ${myTotal}.`);
    expect(host.querySelector('[data-testid="winner"]')?.textContent).not.toContain("Cedar Wren");

    // 2. Stored group entry with NO link and NO linkSenderName -> standard direct headline, not invite headline
    window.history.replaceState(null, "", "/guess?group=testgroup24");
    saveGame({
      packId: GUESS_PACK.id,
      groupCode: "testgroup24",
      joinedGroups: ["testgroup24"],
      boardNickname: "You",
      boardEntryId: 103,
      phase: "results",
      index: GUESS_PACK.cards.length - 1,
      turn: 0,
      here: [me],
      link: [],
    });
    await act(async () => {
      root!.render(<ChanceGame key="stored-no-invite" pack={GUESS_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();
    expect(host.querySelector('[data-testid="winner"]')?.textContent ?? "").not.toMatch(/beat you|You beat|tied at/);
    expect(host.querySelector('[data-testid="results-totals-line"]')).toBeNull();

    // 3. ?group=testgroup24&n=Maya invite -> names Maya from storedEntries, not Cedar Wren
    window.history.replaceState(null, "", "/guess?group=testgroup24&n=Maya");
    saveGame({
      packId: GUESS_PACK.id,
      groupCode: "testgroup24",
      joinedGroups: ["testgroup24"],
      boardNickname: "You",
      boardEntryId: 103,
      linkSenderName: "Maya",
      phase: "results",
      index: GUESS_PACK.cards.length - 1,
      turn: 0,
      here: [me],
      link: [],
    });
    await act(async () => {
      root!.render(<ChanceGame key="group-query-invite" pack={GUESS_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();
    expect(host.querySelector('[data-testid="winner"]')?.textContent).toBe(`Maya beat you, ${mayaTotal} to ${myTotal}.`);
    expect(host.querySelector('[data-testid="results-board-context"]')?.textContent).toBe(
      "See how you and Maya did.",
    );
    expect(host.querySelector('[data-testid="results-board-context"]')?.textContent).not.toContain("Cedar Wren");
  });

  it("uses the link's sender name or says nothing when a named sender's row is missing (#14822 #15528 follow-up)", async () => {
    const me = makePlayerScore("You", "here", 10);
    const cedar = makePlayerScore("Cedar Wren", "here", 2);
    const devon = makePlayerScore("Devon", "link", 12);
    const baseFetch = globalThis.fetch;

    globalThis.fetch = jest.fn(async (url: string | URL | Request, init?: RequestInit) => {
      const s = String(url);
      if (s.includes("/api/guess/groups/testgroup24")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            group_code: "testgroup24",
            day: GUESS_PACK.id,
            edition_code: GUESS_PACK.code,
            entries: [
              { entry_id: 101, nickname: "Cedar Wren", answers: cedar.guesses.map((g) => g ?? 0), step_times: [10, 10, 10], updated_at: "2025-11-15T18:00:00Z" },
              { entry_id: 103, nickname: "You", answers: me.guesses.map((g) => g ?? 0), step_times: [10, 10, 10], updated_at: "2025-11-15T18:02:00Z" },
            ],
          }),
        } as unknown as Response;
      }
      return baseFetch(url, init);
    }) as typeof fetch;

    root = createRoot(host);

    // 1. Named invite ?n=Maya where Maya is missing from board while Cedar Wren is present -> board line uses "Maya", never "Cedar Wren"
    window.history.replaceState(null, "", "/guess?group=testgroup24&n=Maya");
    saveGame({
      packId: GUESS_PACK.id,
      groupCode: "testgroup24",
      joinedGroups: ["testgroup24"],
      boardNickname: "You",
      boardEntryId: 103,
      linkSenderName: "Maya",
      phase: "results",
      index: GUESS_PACK.cards.length - 1,
      turn: 0,
      here: [me],
      link: [],
    });
    await act(async () => {
      root!.render(<ChanceGame key="missing-sender-url" pack={GUESS_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();
    const urlCtx = host.querySelector('[data-testid="results-board-context"]')?.textContent ?? "";
    expect(urlCtx).toBe("See how you and Maya did.");
    expect(urlCtx).not.toContain("Cedar Wren");

    // 2. Named invite without URL ?n= when Maya is missing while Cedar Wren (board) and Devon (link) exist -> never names Cedar Wren or Devon
    window.history.replaceState(null, "", "/guess?group=testgroup24");
    saveGame({
      packId: GUESS_PACK.id,
      groupCode: "testgroup24",
      joinedGroups: ["testgroup24"],
      boardNickname: "You",
      boardEntryId: 103,
      linkSenderName: "Maya",
      phase: "results",
      index: GUESS_PACK.cards.length - 1,
      turn: 0,
      here: [me],
      link: [devon],
    });
    await act(async () => {
      root!.render(<ChanceGame key="missing-sender-no-url" pack={GUESS_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();
    const fallbackCtx = host.querySelector('[data-testid="results-board-context"]')?.textContent ?? "";
    expect(fallbackCtx).not.toContain("Cedar Wren");
    expect(fallbackCtx).not.toContain("Devon");
    // Call 313: headline reflects the group winner rather than "Devon beat you" or a stranger on the day's board.
    expect(host.querySelector('[data-testid="winner"]')?.textContent ?? "").toBe("Devon won your group.");
  });
});
