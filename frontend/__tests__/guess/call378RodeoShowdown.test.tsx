/** @jest-environment jsdom */
/**
 * #15868 (Call 378) — Website Showdown & Rodeo items 4 to 7:
 *  - Item 4: End chart starts at the before-card-1 point ("start", 11 points for 10 cards).
 *  - Item 5 (#15860): Standings show "won" beside card count + smaller-miss rule; no lowest-average rule.
 *  - Item 6: Showdown setup screens explain Pure Luck (0-100 random whole number, never sees answer).
 *  - Item 7: Rodeo & Showdown never draw a card with no words, and drop/replace invalid saved-round cards.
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

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => ({
    user: null,
    isLoading: false,
    isAuthenticated: false,
    isAuthAvailable: false,
    authError: null,
    signInWithGoogle: jest.fn(),
    signInWithApple: jest.fn(),
    signOut: jest.fn(),
    getToken: jest.fn(async () => null),
  }),
}));

import { ALL_COPY_BANS, findBannedCopy } from "@/lib/copyBans";
import { hasRodeoCardWords, type RodeoCard } from "@/lib/guess/rodeo";
import { RODEO_BANK } from "@/lib/guess/rodeoBank";
import { decodeServedDeck } from "@/lib/guess/rodeoServed";
import { loadRodeo, saveRodeo } from "@/lib/guess/rodeoStorage";
import {
  placeChancesByCards,
  PURE_LUCK,
  PURE_LUCK_SETUP_LINE,
  SHOWDOWN_CARDS,
  standingsByCards,
} from "@/lib/guess/showdown";
import { loadShowdownRound, saveShowdownRound, type ShowdownRound } from "@/lib/guess/showdownRound";
import { isPlaceholderCardText } from "@/lib/text/noWordsRule";
import RodeoPage from "@/app/guess/rodeo/page";
import ShowdownPage from "@/app/guess/showdown/page";
import { ShowdownBoard, ShowdownSharedResult } from "@/app/guess/showdown/ShowdownSharedResult";
import ShowdownLinkRound from "@/app/guess/showdown/r/[roundCode]/ShowdownLinkRound";
import type { ShowdownSubmittedRoundView } from "@/lib/guess/showdownApi";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushUi(rounds = 6): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

function makeCard(idx: number, overrides: Partial<RodeoCard> = {}): RodeoCard {
  return {
    id: `srv-378-${idx}`,
    topic: "Sports",
    prompt: `Meadowlark Owls win fixture ${idx}`,
    sub: "Invented league game",
    answer: 40 + ((idx * 5) % 45),
    ...overrides,
  };
}

function makeSavedRound(badIndex: number): ShowdownRound {
  const cards = Array.from({ length: SHOWDOWN_CARDS }, (_, idx) =>
    idx === badIndex ? makeCard(idx + 1, { id: `bad-saved-${idx}`, prompt: "<empty>" }) : makeCard(idx + 1),
  );
  const seats = [
    { name: "Maya", misses: [], isLuck: false },
    { name: "Devon", misses: [], isLuck: false },
    { name: PURE_LUCK, misses: [], isLuck: true },
  ];
  const initial = placeChancesByCards(
    seats,
    SHOWDOWN_CARDS,
    cards.map((c) => c.answer),
    () => 0.4,
    200,
  ).first;
  return {
    phase: "guess",
    names: ["Maya", "Devon"],
    seats,
    cards,
    index: badIndex,
    guesses: [50, 50],
    luckGuesses: Array.from({ length: SHOWDOWN_CARDS }, () => 50),
    primaryGuesses: [],
    history: [initial],
    secondHistory: [initial],
    answers: cards.map((c) => c.answer),
    roundId: "s-saved-378",
    readLabel: "Jun 15, 2026",
    served: true,
    serverRound: null,
  };
}

describe("#15868 (Call 378) — Website Rodeo and Showdown items 4 to 7", () => {
  const origFetch = globalThis.fetch;
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    window.localStorage.clear();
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
    jest.restoreAllMocks();
  });

  it("Item 4: ShowdownSharedResult end chart draws 11 points starting before card 1", async () => {
    const cards = Array.from({ length: SHOWDOWN_CARDS }, (_, idx) => makeCard(idx + 1));
    const round: ShowdownSubmittedRoundView = {
      round_code: "round378check",
      share_path: "/guess/showdown/r/round378check",
      created_at: "2026-06-15T12:00:00Z",
      expires_at: "2026-06-22T12:00:00Z",
      seat_count: 2,
      seats_remaining: 0,
      viewer_seat: 1,
      cards: cards.map((c) => ({ ...c })),
      seats: [
        { seat_number: 1, nickname: "Maya", guesses: cards.map((c) => c.answer - 5), submitted_at: "2026-06-15T12:00:00Z" },
        { seat_number: 2, nickname: "Devon", guesses: cards.map((c) => c.answer + 20), submitted_at: "2026-06-15T12:05:00Z" },
      ],
      luck_guesses: cards.map(() => 50),
      result: {
        rankings: [
          { seat_number: 1, nickname: "Maya", cards_won: 7, total_miss: 50 },
          { seat_number: 2, nickname: "Devon", cards_won: 2, total_miss: 200 },
        ],
        winner_seat_numbers: [1],
        is_tie: false,
        pure_luck: { total_miss: 150 },
      },
      rematch_round_code: null,
    };

    await act(async () => {
      root?.render(<ShowdownSharedResult round={round} seatToken="st-demo-1234567890" />);
    });
    await flushUi();

    const chart = host.querySelector('[data-testid="showdown-end-chart"]');
    expect(chart).not.toBeNull();
    expect(chart?.textContent).toContain("start");
    expect(chart?.textContent).toContain("card 5");
    expect(chart?.textContent).toContain("card 10");

    const polylines = Array.from(chart?.querySelectorAll("polyline") ?? []);
    expect(polylines).toHaveLength(3);
    for (const line of polylines) {
      const points = (line.getAttribute("points") ?? "").trim().split(/\s+/);
      expect(points).toHaveLength(SHOWDOWN_CARDS + 1);
    }

    // Equal human starting chances before card 1 begin at the same y-coordinate.
    const humanStartY = polylines
      .filter((p) => !p.getAttribute("stroke-dasharray"))
      .map((p) => (p.getAttribute("points") ?? "").trim().split(/\s+/)[0].split(",")[1]);
    expect(humanStartY).toHaveLength(2);
    expect(humanStartY[0]).toBe(humanStartY[1]);
  });

  it("Item 5 (#15860): standings show 'won' beside card counts and state smaller miss is better", async () => {
    await act(async () => {
      root?.render(
        <ShowdownBoard
          title="Final standings"
          seats={[
            { name: "Maya", misses: [3, 18], isLuck: false },
            { name: "Devon", misses: [12, 4], isLuck: false },
            { name: PURE_LUCK, misses: [35, 30], isLuck: true },
          ]}
          chances={[50, 50, 0]}
          secondChances={[]}
          before={null}
          beforeSecond={null}
          said={null}
          cardsRemain={false}
        />,
      );
    });

    const board = host.querySelector('[data-testid="showdown-board"]');
    expect(board?.textContent).toContain("1 won");
    expect(board?.textContent).toContain("0 won");
    const missRule = board?.querySelector('[data-testid="showdown-miss-rule"]')?.textContent ?? "";
    expect(missRule).toContain("Smaller miss is better");
    expect(board?.textContent?.toLowerCase()).not.toContain("lowest average wins");
    expect(findBannedCopy(board?.textContent ?? "", ALL_COPY_BANS)).toEqual([]);
  });

  it("Item 6: both Showdown setup screens explain Pure Luck before card 1", async () => {
    const validCards = Array.from({ length: 24 }, (_, idx) => makeCard(idx + 1));
    globalThis.fetch = jest.fn(async (url) => {
      const u = String(url);
      if (u.includes("/api/guess/rodeo/cards")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ cards: validCards, read_at: "2026-06-15T12:00:00Z" }),
        };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({
          round_code: "link378demo",
          share_path: "/guess/showdown/r/link378demo",
          created_at: "2026-06-15T12:00:00Z",
          expires_at: "2026-06-22T12:00:00Z",
          seat_count: 1,
          seats_remaining: 5,
          cards: validCards.slice(0, SHOWDOWN_CARDS).map(({ id, topic, prompt, sub }) => ({
            id,
            topic,
            prompt,
            sub,
          })),
          seats: [{ seat_number: 1, nickname: "Maya", submitted_at: "2026-06-15T12:00:00Z" }],
        }),
      };
    }) as unknown as typeof fetch;

    await act(async () => {
      root?.render(<ShowdownPage />);
    });
    await flushUi();

    const localSetupText = host.querySelector('[data-testid="showdown-setup"]')?.textContent ?? "";
    expect(localSetupText).toContain(PURE_LUCK_SETUP_LINE);
    expect(localSetupText).toContain("0 to 100");
    expect(localSetupText).toContain("never sees the answer");
    expect(findBannedCopy(localSetupText, ALL_COPY_BANS)).toEqual([]);

    await act(async () => {
      root?.render(<ShowdownLinkRound initialRoundCode="link378demo" />);
    });
    await flushUi();

    const linkSetupText = host.querySelector('[data-testid="showdown-link-setup"]')?.textContent ?? "";
    expect(linkSetupText).toContain(PURE_LUCK_SETUP_LINE);
    expect(findBannedCopy(linkSetupText, ALL_COPY_BANS)).toEqual([]);
  });

  it("Item 7: placeholder cards are never decoded, dealt, or resumed in Rodeo and Showdown", async () => {
    expect(RODEO_BANK.every((c) => !isPlaceholderCardText(c.prompt))).toBe(true);
    expect(isPlaceholderCardText("<empty>")).toBe(true);
    expect(isPlaceholderCardText("TBD")).toBe(true);
    expect(isPlaceholderCardText("\u200b\u3164")).toBe(true);
    expect(hasRodeoCardWords({ prompt: "Oakridge Hawks beat Cedar Creek" })).toBe(true);

    // 1. decodeServedDeck drops placeholder titles and blanks placeholder subtitles.
    const good20 = Array.from({ length: 20 }, (_, idx) =>
      makeCard(idx + 1, idx === 0 ? { sub: "TBD" } : {}),
    );
    const decoded = decodeServedDeck({
      read_at: "2026-06-15T12:00:00Z",
      cards: [
        makeCard(901, { id: "bad-empty", prompt: "<empty>" }),
        makeCard(902, { id: "bad-tbd", prompt: "  TBD  " }),
        makeCard(903, { id: "bad-hidden", prompt: "\u200b\u3164" }),
        ...good20,
      ],
    });
    expect(decoded).not.toBeNull();
    expect(decoded?.cards).toHaveLength(20);
    expect(decoded?.cards.some((c) => c.id.startsWith("bad-"))).toBe(false);
    expect(decoded?.cards[0].sub).toBe("");

    // 2. Rodeo drops a saved current card holding "<empty>" and deals a valid card while keeping run & plays.
    saveRodeo({
      plays: [{ cardId: "srv-378-1", topic: "Sports", answer: 45, guess: 42 }],
      best: 3,
      run: 1,
      current: {
        card: makeCard(999, { id: "bad-rodeo-saved", prompt: "<empty>" }),
        phase: "guess",
        guess: 50,
        run: 1,
        readLabel: "Jun 15, 2026",
        served: true,
      },
    });
    expect(loadRodeo().current).toBeUndefined();
    expect(loadRodeo().run).toBe(1);

    const servedMixed = Array.from({ length: 22 }, (_, idx) =>
      idx === 0 ? makeCard(999, { id: "bad-served-1", prompt: "<empty>" }) : makeCard(idx + 1),
    );
    globalThis.fetch = jest.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => ({ cards: servedMixed, read_at: "2026-06-15T12:00:00Z" }),
    })) as unknown as typeof fetch;

    await act(async () => {
      root?.render(<RodeoPage />);
    });
    await flushUi();

    const rodeoCardText = host.querySelector('[data-testid="rodeo-card"]')?.textContent ?? "";
    expect(rodeoCardText).toContain("Meadowlark Owls win fixture");
    expect(rodeoCardText).not.toContain("<empty>");

    // 3. Saved Showdown round holding "<empty>" is refused standalone and repaired with a fresh bank card in ShowdownPage.
    saveShowdownRound(null, makeSavedRound(0));
    expect(loadShowdownRound(null)).toBeNull();

    const cleanBank = Array.from({ length: 22 }, (_, idx) => makeCard(idx + 1));
    globalThis.fetch = jest.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => ({ cards: cleanBank, read_at: "2026-06-15T12:00:00Z" }),
    })) as unknown as typeof fetch;

    await act(async () => {
      root?.render(<ShowdownPage />);
    });
    await flushUi();

    const showdownCardText = host.querySelector('[data-testid="showdown-card"]')?.textContent ?? "";
    expect(showdownCardText).toContain("Meadowlark Owls win fixture");
    expect(showdownCardText).not.toContain("<empty>");
    expect(standingsByCards([{ name: "Maya", misses: [1], isLuck: false }])).toHaveLength(1);
  });
});
