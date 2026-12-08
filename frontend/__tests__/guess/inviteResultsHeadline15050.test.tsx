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
import { coinEntry, emptyEntry, fullGuess, totalPoints } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { encodeGroup } from "@/lib/guess/link";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";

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
      expect(totalsEl?.textContent).toContain(`Pure Luck (${coinTotal})`);

      if (c.relation === "ahead") {
        expect(winnerEl?.textContent).toBe(`Maya beat you, ${mayaTotal} to ${myTotal}.`);
        expect(winnerEl?.parentElement?.textContent).not.toContain("🪙");
      } else if (c.relation === "tied") {
        expect(winnerEl?.textContent).toBe(`You and Maya tied at ${myTotal}.`);
      } else {
        expect(winnerEl?.textContent).toBe(`You beat Maya, ${myTotal} to ${mayaTotal}.`);
      }

      // ReturnForecastCard ("Back tomorrow?") sits AFTER StepTable and PublicBoardPanel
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
      expect(Boolean(stepTableEl.compareDocumentPosition(boardEl) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
      expect(Boolean(boardEl.compareDocumentPosition(returnCard) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
      expect(Boolean(resultsEl)).toBe(true);
    }
  });

  it("keeps direct solo player headline unchanged and moves Back tomorrow? after the public board", async () => {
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

    expect(host.querySelector('[data-testid="winner"]')).toBeNull();
    expect(host.querySelector('[data-testid="results-totals-line"]')?.textContent).toBe(
      `You ${myTotal}, Pure Luck ${coinTotal}. You beat Pure Luck by ${myTotal - coinTotal}.`,
    );
    const boardEl = host.querySelector('[data-testid="public-board"]')!;
    const returnCard =
      host.querySelector('[data-testid="return-forecast-card"]') ??
      host.querySelector('[data-testid="return-self-forecast"]')!;
    expect(Boolean(boardEl.compareDocumentPosition(returnCard) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
  });
});
