/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

const mockAuthState = {
  user: null,
  isAuthenticated: false,
  isLoading: false,
  isAuthAvailable: false,
  authError: null,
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

import tailwindConfig from "../../tailwind.config";
import ChanceGame from "@/app/guess/ChanceGame";
import { FriendCard } from "@/app/guess/FriendCard";
import { emptyEntry, fullGuess, pointsFor, totalPoints } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function makePack(): GamePack {
  return {
    ...GUESS_PACK,
    id: "2024-01-15",
    code: "cs1",
    cards: GUESS_PACK.cards.map((c, idx) => ({
      ...c,
      id: `cs-${idx + 1}`,
      prompt: `Sample card ${idx + 1}`,
      short: `Card ${idx + 1}`,
      context: `Context ${idx + 1}`,
    })),
  };
}

function makePlayer(pack: GamePack, name: string, missIndex: number | null, entryId?: number, closeIndex?: number) {
  const entry = emptyEntry(pack, name, entryId ? "server" : "here");
  if (entryId) entry.entryId = entryId;
  pack.cards.forEach((c, idx) => {
    const right = fullGuess(c);
    if (missIndex !== null && idx === missIndex) {
      if (c.kind === "side") entry.guesses[idx] = right === 1 ? 0 : 1;
      else if (c.kind === "versus" || c.kind === "four" || c.kind === "leader") entry.guesses[idx] = right === 0 ? 1 : 0;
      else if (c.kind === "chance") entry.guesses[idx] = right >= 50 ? 10 : 90;
      else entry.guesses[idx] = right;
    } else if (closeIndex !== undefined && idx === closeIndex && c.kind === "chance") {
      // Pick a guess whose server-formula points fall in [8, 11] -> "close" mark (bg-accent-warning).
      let closePick = right;
      for (let g = 0; g <= 100; g += 1) {
        const pts = pointsFor(c, g);
        if (pts >= 8 && pts < 12) {
          closePick = g;
          break;
        }
      }
      entry.guesses[idx] = closePick;
    } else {
      entry.guesses[idx] = right;
    }
  });
  entry.times = [10, 15, 20];
  return entry;
}

function mockJsonResponse(status: number, body: unknown) {
  const text = JSON.stringify(body);
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
    text: async () => text,
    headers: new Headers({ "Content-Type": "application/json" }),
  } as Response;
}

async function flushUi(ticks = 8) {
  for (let i = 0; i < ticks; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

describe("Your Call Sheet 15-card results (#15273)", () => {
  const origFetch = globalThis.fetch;
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    saveBetCheckAnswer("no");
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
    window.scrollTo = jest.fn();
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root!.unmount();
      });
      root = null;
    }
    host.remove();
    globalThis.fetch = origFetch;
  });

  test("solo finisher sees 4-beat Call Sheet: marks, highlights, rank pill (never '--'), 1-card default toggle, inline public board once, StepTable & fun-vote inside More details", async () => {
    const pack = makePack();
    const me = makePlayer(pack, "You", 1);
    const myPoints = totalPoints(pack, me);
    saveGame({
      packId: pack.id,
      groupCode: "solo1",
      boardEntryId: 902,
      boardEntryKey: "k-902",
      boardNickname: "Row Two",
      phase: "results",
      index: pack.cards.length - 1,
      turn: 0,
      here: [me],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?day=${pack.id}&group=solo1`);

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/guess/board")) {
        return mockJsonResponse(200, {
          day: pack.id,
          edition_code: pack.code,
          steps: pack.steps.map((st) => ({ name: st.name })),
          page: 1,
          page_size: 20,
          total_pages: 1,
          total_count: 14,
          entries: [
            { entry_id: 901, rank: 1, nickname: "Row One", points: myPoints + 10, is_me: false, is_group: false },
            { entry_id: 902, rank: 2, nickname: "Row Two", points: myPoints, is_me: true, is_group: false },
          ],
          me: { entry_id: 902, rank: 2, nickname: "Row Two", points: myPoints, is_me: true, is_group: false },
          score_curve: [{ bucket: 0, count: 4 }, { bucket: 9, count: 10 }],
        });
      }
      if (url.includes("/api/guess/groups/solo1")) {
        return mockJsonResponse(200, {
          group_code: "solo1",
          day: pack.id,
          edition_code: pack.code,
          entries: [
            {
              entry_id: 902,
              nickname: "Row Two",
              points: myPoints,
              answers: me.guesses,
              step_times: me.times,
              created_at: "2024-01-15T18:00:00Z",
            },
          ],
        });
      }
      return mockJsonResponse(200, { ok: true });
    }) as typeof fetch;

    await act(async () => {
      root!.render(<ChanceGame pack={pack} isLegacyPack={false} isToday={true} initialGroupCode="solo1" />);
    });
    await flushUi(10);

    // Beat 1: hero + rank pill (never "--") + mark grid + best topic pill
    expect(host.querySelector('[data-testid="results-hero-summary"]')?.className).toContain("min-h-[176px]");
    const rankPill = host.querySelector('[data-testid="results-global-rank-pill"]');
    expect(rankPill?.textContent).toBe("2nd of 14 today");
    expect(rankPill?.textContent).not.toBe("--");
    const marks = Array.from(host.querySelectorAll('[data-testid="results-mark-grid"] [data-mark]'));
    expect(marks).toHaveLength(pack.cards.length);
    for (const el of marks) {
      const m = el.getAttribute("data-mark");
      expect(el.className).not.toContain("bg-accent-success");
      if (m === "hit") expect(el.className).toContain("bg-accent-live");
      else if (m === "close") expect(el.className).toContain("bg-accent-warning");
      else expect(el.className).toContain("bg-surface-elevated");
    }
    expect(host.innerHTML).not.toContain("accent-success");
    expect(host.querySelector('[data-testid="results-best-topic-pill"]')).not.toBeNull();

    // Beat 2: best call + twist + 2-mode toggle defaulting to 1-card highlight
    const bestEl = host.querySelector('[data-testid="highlight-sharpest"]');
    expect(bestEl).not.toBeNull();
    expect(bestEl?.textContent).toContain("Best call");
    expect(bestEl?.textContent).not.toContain("Sharpest call");
    expect(host.querySelector('[data-testid="highlight-twist"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="share-mode-highlight"]')?.getAttribute("aria-selected")).toBe("true");
    expect(host.querySelector('[data-testid="share-highlight-panel"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="share-panel"]')).toBeNull();

    // Toggling switches to Challenge on all 15
    await act(async () => {
      (host.querySelector('[data-testid="share-mode-all15"]') as HTMLButtonElement).click();
    });
    expect(host.querySelector('[data-testid="share-panel"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="share-highlight-panel"]')).toBeNull();

    // Beat 3: solo inline public board rendered AT MOST ONCE in DOM, StepTable inside More details
    const moreDetails = host.querySelector('[data-testid="results-more-details"]')!;
    const boards = host.querySelectorAll('[data-testid="public-board"]');
    expect(boards).toHaveLength(1);
    expect(moreDetails.contains(boards[0])).toBe(false);
    expect(moreDetails.querySelector('[data-testid="step-table"]')).not.toBeNull();

    // Beat 4: fun-vote sits inside More details, leaving at most 1 optional survey above it
    expect(moreDetails.querySelector('[data-testid="fun-vote"]')).not.toBeNull();
    expect(host.querySelectorAll('[data-testid="fun-vote"]')).toHaveLength(1);
  });

  test("2-player group keeps StepTable on top, folds public board by default, and toggles See/Hide board cleanly", async () => {
    const pack = makePack();
    const me = makePlayer(pack, "Maya", 1);
    const friend = makePlayer(pack, "Sam", 3, 701);
    const myPoints = totalPoints(pack, me);
    const friendPoints = totalPoints(pack, friend);
    saveGame({
      packId: pack.id,
      groupCode: "grp2",
      boardEntryId: 702,
      boardEntryKey: "k-702",
      boardNickname: "Maya",
      phase: "results",
      index: pack.cards.length - 1,
      turn: 0,
      here: [me],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?day=${pack.id}&group=grp2`);

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/guess/board")) {
        return mockJsonResponse(200, {
          day: pack.id,
          edition_code: pack.code,
          steps: pack.steps.map((st) => ({ name: st.name })),
          page: 1,
          page_size: 20,
          total_pages: 1,
          total_count: 10,
          entries: [
            { entry_id: 701, rank: 1, nickname: "Row A", points: friendPoints, is_me: false, is_group: true },
            { entry_id: 702, rank: 2, nickname: "Row B", points: myPoints, is_me: true, is_group: true },
          ],
          me: { entry_id: 702, rank: 2, nickname: "Row B", points: myPoints, is_me: true, is_group: true },
        });
      }
      if (url.includes("/api/guess/groups/grp2")) {
        return mockJsonResponse(200, {
          group_code: "grp2",
          day: pack.id,
          edition_code: pack.code,
          entries: [
            {
              entry_id: 701,
              nickname: "Sam",
              points: friendPoints,
              answers: friend.guesses,
              step_times: friend.times,
              created_at: "2024-01-15T17:00:00Z",
            },
            {
              entry_id: 702,
              nickname: "Maya",
              points: myPoints,
              answers: me.guesses,
              step_times: me.times,
              created_at: "2024-01-15T18:00:00Z",
            },
          ],
        });
      }
      return mockJsonResponse(200, { ok: true });
    }) as typeof fetch;

    await act(async () => {
      root!.render(<ChanceGame pack={pack} isLegacyPack={false} isToday={true} initialGroupCode="grp2" />);
    });
    await flushUi(10);

    const moreDetails = host.querySelector('[data-testid="results-more-details"]')!;
    const stepTable = host.querySelector('[data-testid="step-table"]')!;
    expect(moreDetails.contains(stepTable)).toBe(false);

    // Public board starts folded inside More details (exactly 1 in DOM).
    let boards = host.querySelectorAll('[data-testid="public-board"]');
    expect(boards).toHaveLength(1);
    expect(moreDetails.contains(boards[0])).toBe(true);

    const dayLink = host.querySelector('[data-testid="everyone-today-link"]') as HTMLButtonElement;
    expect(dayLink.textContent).toBe("2nd of 10 today · See board");

    await act(async () => {
      dayLink.click();
    });

    // After toggling open, link remains mounted reading Hide board, and public board renders inline once.
    expect(host.querySelector('[data-testid="everyone-today-link"]')?.textContent).toBe("2nd of 10 today · Hide board");
    boards = host.querySelectorAll('[data-testid="public-board"]');
    expect(boards).toHaveLength(1);
    expect(moreDetails.contains(boards[0])).toBe(false);
  });

  test("FriendCard supports chance slider cards and compares closeness after Lock in", async () => {
    const pack = makePack();
    const chanceIdx = pack.cards.findIndex((c) => c.kind === "chance");
    expect(chanceIdx).toBeGreaterThanOrEqual(0);
    const chanceCard = pack.cards[chanceIdx];
    const right = fullGuess(chanceCard);
    const friendPick = Math.max(0, Math.min(100, right >= 50 ? right - 25 : right + 25));
    const onPlay = jest.fn();

    await act(async () => {
      root!.render(
        <FriendCard
          pack={pack}
          asked={{ index: chanceIdx, pick: friendPick }}
          isToday
          onPlay={onPlay}
        />,
      );
    });

    const lockBtn = host.querySelector('[data-testid="friend-card-lock"]') as HTMLButtonElement;
    expect(lockBtn).not.toBeNull();
    await act(async () => {
      lockBtn.click();
    });

    expect(host.querySelector('[data-testid="friend-card-answered"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="friend-compare"]')?.textContent?.length).toBeGreaterThan(0);
    expect(host.querySelector('[data-testid="friend-card-play"]')).not.toBeNull();
  });

  test("all-hit (15/15) and mixed games use defined visible fill tokens (bg-accent-live/warning/surface-elevated) in both solo and group layouts", async () => {
    const colors = (tailwindConfig.theme?.extend?.colors ?? {}) as Record<string, Record<string, string>>;
    expect(colors.accent?.live).toBeTruthy();
    expect(colors.accent?.warning).toBeTruthy();
    expect(colors.surface?.elevated).toBeTruthy();
    expect(colors.kit?.accent).toBeTruthy();
    expect(colors.accent?.success).toBeUndefined();

    const pack = makePack();
    const chanceIdx = pack.cards.findIndex((c) => c.kind === "chance");

    for (const mode of ["solo", "group"] as const) {
      for (const variant of ["perfect", "mixed"] as const) {
        window.localStorage.clear();
        saveBetCheckAnswer("no");
        const me =
          variant === "perfect"
            ? makePlayer(pack, mode === "solo" ? "You" : "Maya", null)
            : makePlayer(pack, mode === "solo" ? "You" : "Maya", 1, undefined, chanceIdx);
        const friend = makePlayer(pack, "Sam", 2, 701);
        const myPoints = totalPoints(pack, me);
        const friendPoints = totalPoints(pack, friend);
        const groupCode = `${mode}_${variant}`;

        saveGame({
          packId: pack.id,
          groupCode,
          boardEntryId: 702,
          boardEntryKey: "k-702",
          boardNickname: mode === "solo" ? "Row Two" : "Maya",
          phase: "results",
          index: pack.cards.length - 1,
          turn: 0,
          here: [me],
          link: [],
        });

        globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
          const url = String(input);
          if (url.includes("/api/guess/board")) {
            return mockJsonResponse(200, {
              day: pack.id,
              edition_code: pack.code,
              steps: pack.steps.map((st) => ({ name: st.name })),
              page: 1,
              page_size: 20,
              total_pages: 1,
              total_count: 10,
              entries: [
                { entry_id: 702, rank: 1, nickname: "Row Two", points: myPoints, is_me: true, is_group: mode === "group" },
              ],
              me: { entry_id: 702, rank: 1, nickname: "Row Two", points: myPoints, is_me: true, is_group: mode === "group" },
            });
          }
          if (url.includes(`/api/guess/groups/${groupCode}`)) {
            const entries =
              mode === "group"
                ? [
                    { entry_id: 701, nickname: "Sam", points: friendPoints, answers: friend.guesses, step_times: friend.times },
                    { entry_id: 702, nickname: "Maya", points: myPoints, answers: me.guesses, step_times: me.times },
                  ]
                : [{ entry_id: 702, nickname: "Row Two", points: myPoints, answers: me.guesses, step_times: me.times }];
            return mockJsonResponse(200, {
              group_code: groupCode,
              day: pack.id,
              edition_code: pack.code,
              entries,
            });
          }
          return mockJsonResponse(200, { ok: true });
        }) as typeof fetch;

        await act(async () => {
          root!.render(<ChanceGame pack={pack} isLegacyPack={false} isToday={true} initialGroupCode={groupCode} />);
        });
        await flushUi(10);

        const markNodes = Array.from(host.querySelectorAll('[data-testid="results-mark-grid"] [data-mark]'));
        expect(markNodes).toHaveLength(15);
        expect(host.innerHTML).not.toContain("accent-success");

        const hits = markNodes.filter((n) => n.getAttribute("data-mark") === "hit");
        const closes = markNodes.filter((n) => n.getAttribute("data-mark") === "close");
        const misses = markNodes.filter((n) => n.getAttribute("data-mark") === "miss");

        if (variant === "perfect") {
          expect(hits).toHaveLength(15);
        } else {
          expect(hits.length).toBeGreaterThan(0);
          expect(misses.length).toBeGreaterThan(0);
          expect(closes.length).toBeGreaterThan(0);
        }

        for (const el of hits) {
          expect(el.className).toContain("bg-accent-live");
        }
        for (const el of closes) {
          expect(el.className).toContain("bg-accent-warning");
        }
        for (const el of misses) {
          expect(el.className).toContain("border-surface-border");
          expect(el.className).toContain("bg-surface-elevated");
        }

        await act(async () => {
          root!.unmount();
        });
        root = createRoot(host);
      }
    }
  });

  test("Checker #8230641155: invited finishers keep #15050 comparison first AND show results-global-rank-pill + all 15 visibly filled marks across sender match modes, score orders, and restored finishes", async () => {
    const pack = makePack();
    const chanceIdx = pack.cards.findIndex((c) => c.kind === "chance");

    // Helper building an entry with `correctCount` exact hits (and a close/miss on remaining cards).
    const makeScoredEntry = (name: string, from: "here" | "link" | "server", correctCount: number, entryId?: number) => {
      const entry = emptyEntry(pack, name, from);
      if (entryId) entry.entryId = entryId;
      pack.cards.forEach((c, idx) => {
        const right = fullGuess(c);
        if (idx < correctCount) {
          entry.guesses[idx] = right;
        } else if (idx === chanceIdx && c.kind === "chance") {
          let closePick = right;
          for (let g = 0; g <= 100; g += 1) {
            const pts = pointsFor(c, g);
            if (pts >= 8 && pts < 12) {
              closePick = g;
              break;
            }
          }
          entry.guesses[idx] = closePick;
        } else if (c.kind === "side") {
          entry.guesses[idx] = right === 1 ? 0 : 1;
        } else if (c.kind === "versus" || c.kind === "four" || c.kind === "leader") {
          entry.guesses[idx] = right === 0 ? 1 : 0;
        } else if (c.kind === "chance") {
          entry.guesses[idx] = right >= 50 ? 5 : 95;
        } else {
          entry.guesses[idx] = 0;
        }
      });
      entry.times = [10, 15, 20];
      return entry;
    };

    const cases = [
      { matchKind: "link", myHits: 14, senderHits: 10, restored: false, expectedHeadline: /^You beat Riley,/ },
      { matchKind: "link", myHits: 10, senderHits: 10, restored: true, expectedHeadline: /^You and Riley tied at / },
      { matchKind: "link", myHits: 8, senderHits: 14, restored: false, expectedHeadline: /^Riley beat you,/ },
      { matchKind: "board_name", myHits: 14, senderHits: 10, restored: true, expectedHeadline: /^You beat Riley,/ },
      { matchKind: "board_name", myHits: 10, senderHits: 10, restored: false, expectedHeadline: /^You and Riley tied at / },
      { matchKind: "board_entry_id", myHits: 8, senderHits: 14, restored: true, expectedHeadline: /^Riley beat you,/ },
    ] as const;

    for (const tc of cases) {
      window.localStorage.clear();
      saveBetCheckAnswer("no");

      const me = makeScoredEntry("You", "here", tc.myHits);
      const sender = makeScoredEntry(
        "Riley",
        tc.matchKind === "link" ? "link" : "server",
        tc.senderHits,
        tc.matchKind === "link" ? undefined : 711,
      );
      const myPoints = totalPoints(pack, me);
      const senderPoints = totalPoints(pack, sender);
      const groupCode = `inv_${tc.matchKind}_${tc.myHits}`;

      const query =
        tc.matchKind === "board_entry_id"
          ? `/guess?day=${pack.id}&group=${groupCode}&e=711`
          : tc.matchKind === "board_name"
            ? `/guess?day=${pack.id}&group=${groupCode}&n=Riley`
            : `/guess?day=${pack.id}&group=${groupCode}`;
      window.history.replaceState({}, "", query);

      saveGame({
        packId: pack.id,
        groupCode,
        boardEntryId: 712,
        boardEntryKey: "k-712",
        boardNickname: "Player 7120",
        linkSenderName: tc.matchKind === "board_name" ? "Riley" : null,
        linkSenderEntryId: tc.matchKind === "board_entry_id" ? 711 : null,
        phase: "results",
        index: pack.cards.length - 1,
        turn: 0,
        here: [me],
        link: tc.matchKind === "link" ? [sender] : [],
      });

      globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/api/guess/board")) {
          return mockJsonResponse(200, {
            day: pack.id,
            edition_code: pack.code,
            steps: pack.steps.map((st) => ({ name: st.name })),
            page: 1,
            page_size: 20,
            total_pages: 1,
            total_count: 18,
            entries: [
              { entry_id: 711, rank: 2, nickname: "Row A", points: senderPoints, is_me: false, is_group: true },
              { entry_id: 712, rank: 3, nickname: "Row B", points: myPoints, is_me: true, is_group: true },
            ],
            me: { entry_id: 712, rank: 3, nickname: "Row B", points: myPoints, is_me: true, is_group: true },
          });
        }
        if (url.includes(`/api/guess/groups/${groupCode}`)) {
          const entries =
            tc.matchKind === "link"
              ? [{ entry_id: 712, nickname: "Player 7120", points: myPoints, answers: me.guesses, step_times: me.times }]
              : [
                  { entry_id: 711, nickname: "Riley", points: senderPoints, answers: sender.guesses, step_times: sender.times },
                  { entry_id: 712, nickname: "Player 7120", points: myPoints, answers: me.guesses, step_times: me.times },
                ];
          return mockJsonResponse(200, {
            group_code: groupCode,
            day: pack.id,
            edition_code: pack.code,
            entries,
          });
        }
        return mockJsonResponse(200, { ok: true });
      }) as typeof fetch;

      await act(async () => {
        root!.render(<ChanceGame pack={pack} isLegacyPack={false} isToday={true} initialGroupCode={groupCode} />);
      });
      await flushUi(10);

      const winnerEl = host.querySelector('[data-testid="winner"]')!;
      const totalsEl = host.querySelector('[data-testid="results-totals-line"]')!;
      const rankPill = host.querySelector('[data-testid="results-global-rank-pill"]')!;
      const markGrid = host.querySelector('[data-testid="results-mark-grid"]')!;

      // #15050 comparison comes FIRST, followed by available standing and all 15 visibly filled marks.
      expect(winnerEl.textContent).toMatch(tc.expectedHeadline);
      expect(rankPill).not.toBeNull();
      expect(rankPill.textContent).toBe("3rd of 18 today");
      expect(markGrid).not.toBeNull();
      expect(Boolean(winnerEl.compareDocumentPosition(rankPill) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
      expect(Boolean(totalsEl.compareDocumentPosition(rankPill) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
      expect(Boolean(rankPill.compareDocumentPosition(markGrid) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);

      const marks = Array.from(markGrid.querySelectorAll("[data-mark]"));
      expect(marks).toHaveLength(15);
      expect(host.innerHTML).not.toContain("accent-success");
      for (const el of marks) {
        const m = el.getAttribute("data-mark");
        if (m === "hit") expect(el.className).toContain("bg-accent-live");
        else if (m === "close") expect(el.className).toContain("bg-accent-warning");
        else expect(el.className).toContain("bg-surface-elevated");
      }

      // Opening More details preserves hero standing and marks identically.
      const details = host.querySelector('[data-testid="results-more-details"]') as HTMLDetailsElement;
      await act(async () => {
        details.open = true;
        details.dispatchEvent(new Event("toggle"));
      });
      expect(host.querySelector('[data-testid="results-global-rank-pill"]')?.textContent).toBe("3rd of 18 today");
      expect(host.querySelectorAll('[data-testid="results-mark-grid"] [data-mark]')).toHaveLength(15);

      await act(async () => {
        root!.unmount();
      });
      root = createRoot(host);
    }
  });
});
