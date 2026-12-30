/** @jest-environment jsdom */
import React, { act } from "react";
import fs from "node:fs";
import path from "node:path";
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
import PureLuckFace, { PURE_LUCK_LABELS, type PureLuckPose } from "@/app/guess/PureLuckFace";
import { ShowdownBoard, ShowdownSharedResult } from "@/app/guess/showdown/ShowdownSharedResult";
import { coinEntry, emptyEntry, fullGuess, totalPoints } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { PURE_LUCK, type Seat, SHOWDOWN_CARDS } from "@/lib/guess/showdown";
import type { ShowdownSubmittedRoundView } from "@/lib/guess/showdownApi";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";

import { playFiles } from "../helpers/playSource";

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

function makePlayerScore(name: string, correct: boolean) {
  const entry = emptyEntry(GUESS_PACK, name, "here");
  GUESS_PACK.cards.forEach((card, idx) => {
    if (correct) {
      entry.guesses[idx] = fullGuess(card);
    } else if (card.kind === "side") {
      entry.guesses[idx] = card.answer >= 50 ? 0 : 1;
    } else if (card.kind === "versus" || card.kind === "four" || card.kind === "leader") {
      entry.guesses[idx] = fullGuess(card) === 0 ? 1 : 0;
    } else if (card.kind === "count") {
      entry.guesses[idx] = card.answer > card.max / 2 ? 0 : card.max;
    } else if (card.kind === "duo") {
      entry.guesses[idx] = card.parts[0].answer > 50 ? 0 : 100 * 101 + 100;
    } else {
      entry.guesses[idx] = card.answer > 50 ? 0 : 100;
    }
  });
  return entry;
}

describe("#15177 Pure Luck gets a face and no coin/flip remains in the game", () => {
  const origFetch = globalThis.fetch;
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    window.localStorage.clear();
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
            entries: [],
            pure_luck: {
              nickname: "Pure Luck",
              points: 85,
              step_points: [30, 15, 40],
              step_labels: ["3/5", "1/5", "40"],
            },
            me: null,
          }),
        } as unknown as Response;
      }
      if (s.includes("/api/guess/return-forecast-config")) {
        return { ok: true, status: 200, json: async () => ({ pct: null, basis: "" }) } as unknown as Response;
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

  it("ships scaled head (<44px) and full (>=44px) PNGs for all 6 poses and enforces fixed square box + exact spoken alt labels", async () => {
    const poses: PureLuckPose[] = ["idle", "picking", "right", "wrong", "grumpy", "ooh"];
    expect(PURE_LUCK_LABELS.grumpy).toBe("Pure Luck, grumpy that you beat it");
    expect(PURE_LUCK_LABELS.ooh).toBe("Pure Luck, surprised it won");
    const pngSig = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
    for (const pose of poses) {
      expect(fs.existsSync(path.join(__dirname, "../..", `public/guess/pure-luck-${pose}.svg`))).toBe(false);
      for (const suffix of ["-head.png", ".png"]) {
        const pngPath = path.join(__dirname, "../..", `public/guess/pure-luck-${pose}${suffix}`);
        expect(fs.existsSync(pngPath)).toBe(true);
        const buf = fs.readFileSync(pngPath);
        expect(buf.subarray(0, 8).equals(pngSig)).toBe(true);
        expect(buf.readUInt32BE(16)).toBeLessThan(suffix === "-head.png" ? 512 : 1024);
      }
    }

    root = createRoot(host);
    for (const pose of poses) {
      await act(async () => {
        root!.render(<PureLuckFace pose={pose} size={14} />);
      });
      const smallImg = host.querySelector('[data-testid="pure-luck-face"]') as HTMLImageElement;
      expect(smallImg.getAttribute("src")).toBe(`/guess/pure-luck-${pose}-head.png`);
      expect(smallImg.getAttribute("alt")).toBe(PURE_LUCK_LABELS[pose]);
      expect(Number(smallImg.getAttribute("width"))).toBeGreaterThanOrEqual(22);
      expect(Number(smallImg.getAttribute("height"))).toBeGreaterThanOrEqual(22);

      await act(async () => {
        root!.render(<PureLuckFace pose={pose} size={56} />);
      });
      const largeImg = host.querySelector('[data-testid="pure-luck-face"]') as HTMLImageElement;
      expect(largeImg.getAttribute("src")).toBe(`/guess/pure-luck-${pose}.png`);
      expect(largeImg.getAttribute("alt")).toBe(PURE_LUCK_LABELS[pose]);
      expect(Number(largeImg.getAttribute("width"))).toBe(56);
      expect(Number(largeImg.getAttribute("height"))).toBe(56);
    }
  });

  it("has no coin/flip wording or gambling emoji in website guess game UI files", () => {
    const rootDir = path.join(__dirname, "../..");
    const files = new Set([
      ...playFiles("app/guess/DailyGame.tsx"),
      ...playFiles("app/guess/rodeo/page.tsx"),
      ...playFiles("app/guess/showdown/page.tsx"),
      "lib/guess/roast.ts",
    ]);
    expect([...files]).toEqual(expect.arrayContaining(["app/guess/CardFace.tsx", "app/guess/PureLuckFace.tsx", "app/guess/RodeoGame.tsx", "app/guess/ShowdownGame.tsx"]));
    for (const rel of files) {
      const raw = fs.readFileSync(path.join(rootDir, rel), "utf8");
      const codeOnly = raw.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/.*$/gm, "");
      const uiLiterals = codeOnly.match(/"[^"\n]*"|'[^'\n]*'|>[^<>\n{}]+</g) ?? [];
      for (const lit of uiLiterals) {
        if (
          /lucide|test|svg/i.test(lit) ||
          (rel === "lib/guess/roast.ts" && (lit === '"flip"' || lit === '"coin"'))
        ) {
          continue;
        }
        expect({ rel, lit, forbiddenEmoji: /(?:🪙|🎲|🃏|🎰|🎡)/u.test(lit) }).toEqual({ rel, lit, forbiddenEmoji: false });
        expect({ rel, lit, coinOrFlip: /\b(coin|flip|flips)\b/i.test(lit) }).toEqual({ rel, lit, coinOrFlip: false });
      }
    }
  });

  it("renders Pure Luck face on start rules, card 1 intro + picking chip, reveal right/wrong, public board pill, and results", async () => {
    root = createRoot(host);
    await act(async () => {
      root!.render(<ChanceGame pack={GUESS_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();

    expect(host.textContent).toContain("Pure Luck plays too. It picks at random on every card. Beat it.");
    expect(host.textContent).not.toContain("🪙");
    expect(host.textContent).not.toMatch(/\bflip\b/i);
    expect(host.querySelector('[data-testid="pure-luck-face"][data-pose="idle"]')).not.toBeNull();

    saveBetCheckAnswer("no");
    await act(async () => {
      (host.querySelector('[data-testid="start-button"]') as HTMLButtonElement).click();
    });
    await flushUi();

    // Card 1 intro + picking face in top score chip
    const introEl = host.querySelector('[data-testid="pure-luck-intro"]');
    expect(introEl?.textContent).toBe("You're up against Pure Luck, which picks at random. Beat it.");
    expect(introEl?.querySelector('[data-testid="pure-luck-face"][data-pose="idle"]')).not.toBeNull();
    const boardChipFace = host.querySelector('[data-testid="board"] [data-testid="pure-luck-face"]');
    expect(boardChipFace?.getAttribute("data-pose")).toBe("picking");

    // Lock card 1 -> reveal shows right or wrong face (never P dot or coin)
    await act(async () => {
      (host.querySelector('[data-testid="tap-0"]') as HTMLButtonElement).click();
    });
    await act(async () => {
      (host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement).click();
    });
    await flushUi();

    const revealBoardFace = host.querySelector('[data-testid="board"] [data-testid="pure-luck-face"]');
    const pose = revealBoardFace?.getAttribute("data-pose");
    expect(pose === "right" || pose === "wrong").toBe(true);
    const choicesFace = host.querySelector('[data-testid="choices"] [data-testid="pure-luck-face"]');
    expect(choicesFace?.getAttribute("data-pose")).toBe(pose);

    // Results when player beats Pure Luck -> trophy + 56px grumpy face above totals, plus grumpy in StepTable & PublicBoard pill
    saveGame({
      packId: GUESS_PACK.id,
      phase: "results",
      index: GUESS_PACK.cards.length - 1,
      turn: 0,
      here: [makePlayerScore("You", true)],
      link: [],
    });
    await act(async () => {
      root!.render(<ChanceGame key="res-win" pack={GUESS_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();

    expect(host.querySelector('[data-testid="results"]')?.textContent).toContain("🏆");
    expect(host.querySelector('[data-testid="results-hero-summary"] [data-testid="pure-luck-face"]')?.getAttribute("data-pose")).toBe("grumpy");
    expect(host.querySelector('[data-testid="results"] [data-testid="pure-luck-face"][data-pose="wrong"]')).toBeNull();
    expect(host.querySelector('[data-testid="step-table"] [data-testid="pure-luck-face"]')?.getAttribute("data-pose")).toBe("grumpy");
    const pill = host.querySelector('[data-testid="public-board-pure-luck-pill"]');
    expect(pill?.textContent).toBe("Random");
    expect(pill?.querySelector('[data-testid="pure-luck-face"]')?.getAttribute("data-pose")).toBe("grumpy");
    expect(host.textContent).not.toContain("🪙");

    // Results when Pure Luck wins -> surprised (ooh) face on hero, step-table & public board pill
    const losingMe = makePlayerScore("You", false);
    expect(totalPoints(GUESS_PACK, coinEntry(GUESS_PACK))).toBeGreaterThan(totalPoints(GUESS_PACK, losingMe));
    saveGame({
      packId: GUESS_PACK.id,
      phase: "results",
      index: GUESS_PACK.cards.length - 1,
      turn: 0,
      here: [losingMe],
      link: [],
    });
    await act(async () => {
      root!.render(<ChanceGame key="res-loss" pack={GUESS_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();

    expect(coinEntry(GUESS_PACK).from).toBe("house");
    expect(host.querySelector('[data-testid="results-hero-summary"] [data-testid="pure-luck-face"][data-pose="ooh"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="step-table"] [data-testid="pure-luck-face"]')?.getAttribute("data-pose")).toBe("ooh");
    expect(host.textContent).not.toContain("🪙");
  });

  it("keeps solo Pure Luck heading and face visible when a board leader is ahead (Call 297)", async () => {
    const coin = coinEntry(GUESS_PACK);
    const coinTotal = totalPoints(GUESS_PACK, coin);
    const losingMe = makePlayerScore("You", false);
    const winningMe = makePlayerScore("You", true);
    const tiedMe = { ...emptyEntry(GUESS_PACK, "You", "here"), guesses: [...coin.guesses] };
    expect(totalPoints(GUESS_PACK, losingMe)).toBeLessThan(coinTotal);
    expect(totalPoints(GUESS_PACK, tiedMe)).toBe(coinTotal);
    expect(totalPoints(GUESS_PACK, winningMe)).toBeGreaterThan(coinTotal);

    const boardLeaderEntry = {
      id: 901,
      rank: 1,
      nickname: "Maya",
      points: 999,
      step_points: [100, 100, 799],
      step_labels: ["5/5", "5/5", "799"],
      is_you: false,
      submitted_at: "2025-11-15T12:00:00Z",
    };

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
            entries: [boardLeaderEntry],
            pure_luck: {
              nickname: "Pure Luck",
              points: coinTotal,
              step_points: [30, 15, 40],
              step_labels: ["3/5", "1/5", "40"],
            },
            me: null,
          }),
        } as unknown as Response;
      }
      if (s.includes("/api/guess/return-forecast-config")) {
        return { ok: true, status: 200, json: async () => ({ pct: null, basis: "" }) } as unknown as Response;
      }
      return { ok: true, status: 200, json: async () => ({}) } as unknown as Response;
    }) as typeof fetch;

    root = createRoot(host);

    // 1. Board leader ahead + Pure Luck beats player -> heading and right face stay visible
    saveGame({
      packId: GUESS_PACK.id,
      phase: "results",
      index: GUESS_PACK.cards.length - 1,
      turn: 0,
      here: [losingMe],
      link: [],
    });
    await act(async () => {
      root!.render(<ChanceGame key="leader-loss" pack={GUESS_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();

    expect(host.querySelector('[data-testid="winner"]')?.textContent).toBe("Pure Luck wins. Ouch.");
    expect(host.querySelector('[data-testid="results-hero-summary"] [data-testid="pure-luck-face"]')?.getAttribute("data-pose")).toBe("ooh");
    expect(host.querySelector('[data-testid="results-totals-line"]')?.textContent).toContain("Pure Luck beat you by");

    // 2. Board leader ahead + player ties Pure Luck -> heading and idle face stay visible
    saveGame({
      packId: GUESS_PACK.id,
      phase: "results",
      index: GUESS_PACK.cards.length - 1,
      turn: 0,
      here: [tiedMe],
      link: [],
    });
    await act(async () => {
      root!.render(<ChanceGame key="leader-tie" pack={GUESS_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();

    expect(host.querySelector('[data-testid="winner"]')?.textContent).toBe("You tied Pure Luck.");
    expect(host.querySelector('[data-testid="results"] [data-testid="pure-luck-face"]')?.getAttribute("data-pose")).toBe("idle");
    expect(host.querySelector('[data-testid="results-totals-line"]')?.textContent).toContain("You tied Pure Luck.");

    // 3. Board leader ahead + player beats Pure Luck -> "You beat Pure Luck.", trophy and 56px grumpy face
    saveGame({
      packId: GUESS_PACK.id,
      phase: "results",
      index: GUESS_PACK.cards.length - 1,
      turn: 0,
      here: [winningMe],
      link: [],
    });
    await act(async () => {
      root!.render(<ChanceGame key="leader-win" pack={GUESS_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();

    expect(host.querySelector('[data-testid="winner"]')?.textContent).toBe("You beat Pure Luck.");
    expect(host.querySelector('[data-testid="results-totals-line"]')?.textContent).toContain("You beat Pure Luck by");
    expect(
      host.querySelector('[data-testid="results-hero-summary"] [data-testid="pure-luck-face"]')?.getAttribute("data-pose"),
    ).toBe("grumpy");
  });

  it("845: A places grumpy/ooh/idle on Showdown final standings for players and keeps idle for unplayed spectators", async () => {
    const seatsWin: Seat[] = [
      { name: "Maya", misses: Array(SHOWDOWN_CARDS).fill(2), isLuck: false },
      { name: PURE_LUCK, misses: Array(SHOWDOWN_CARDS).fill(18), isLuck: true },
    ];
    root = createRoot(host);
    await act(async () => {
      root!.render(
        <ShowdownBoard
          title="Final standings"
          seats={seatsWin}
          chances={[]}
          secondChances={[]}
          before={null}
          beforeSecond={null}
          said={null}
          cardsRemain={false}
          pureLuckPose="grumpy"
        />,
      );
    });
    expect(host.querySelector('[data-testid="showdown-board"] [data-testid="pure-luck-face"]')?.getAttribute("data-pose")).toBe("grumpy");

    const cards = Array.from({ length: SHOWDOWN_CARDS }, (_, idx) => ({
      id: `sd-${idx}`,
      prompt: `Sample Card ${idx + 1}`,
      sub: "Sample context",
      topic: "Sports",
      answer: 50,
    }));
    const sharedRound: ShowdownSubmittedRoundView = {
      round_code: "round845a",
      share_path: "/guess/showdown/r/round845a",
      created_at: "2024-11-15T00:00:00Z",
      expires_at: "2024-11-22T00:00:00Z",
      seat_count: 2,
      seats_remaining: 0,
      rematch_round_code: null,
      viewer_seat: 1,
      cards,
      luck_guesses: Array(SHOWDOWN_CARDS).fill(20),
      seats: [
        { seat_number: 1, nickname: "Maya", guesses: Array(SHOWDOWN_CARDS).fill(48), submitted_at: "2024-11-15T00:00:00Z" },
        { seat_number: 2, nickname: "Devon", guesses: Array(SHOWDOWN_CARDS).fill(10), submitted_at: "2024-11-15T00:01:00Z" },
      ],
      result: {
        rankings: [
          { seat_number: 1, nickname: "Maya", cards_won: 10, total_miss: 20 },
          { seat_number: 2, nickname: "Devon", cards_won: 0, total_miss: 400 },
        ],
        winner_seat_numbers: [1],
        is_tie: false,
        pure_luck: { total_miss: 300 },
      },
    };

    // Viewer (seat_number 1) played & beat Pure Luck -> grumpy
    await act(async () => {
      root!.render(<ShowdownSharedResult round={sharedRound} seatToken="tok-maya" />);
    });
    expect(host.querySelector('[data-testid="showdown-board"] [data-testid="pure-luck-face"]')?.getAttribute("data-pose")).toBe("grumpy");

    // Viewer (seat_number 1) played & lost to Pure Luck even though Seat 2 won -> ooh
    const lostRound: ShowdownSubmittedRoundView = {
      ...sharedRound,
      luck_guesses: Array(SHOWDOWN_CARDS).fill(49),
      seats: [
        { seat_number: 1, nickname: "Maya", guesses: Array(SHOWDOWN_CARDS).fill(10), submitted_at: "2024-11-15T00:00:00Z" },
        { seat_number: 2, nickname: "Devon", guesses: Array(SHOWDOWN_CARDS).fill(50), submitted_at: "2024-11-15T00:01:00Z" },
      ],
    };
    await act(async () => {
      root!.render(<ShowdownSharedResult round={lostRound} seatToken="tok-maya" />);
    });
    expect(host.querySelector('[data-testid="showdown-board"] [data-testid="pure-luck-face"]')?.getAttribute("data-pose")).toBe("ooh");

    // Tied score -> idle
    const tiedRound: ShowdownSubmittedRoundView = {
      ...sharedRound,
      luck_guesses: Array(SHOWDOWN_CARDS).fill(48),
      seats: [
        { seat_number: 1, nickname: "Maya", guesses: Array(SHOWDOWN_CARDS).fill(48), submitted_at: "2024-11-15T00:00:00Z" },
        { seat_number: 2, nickname: "Devon", guesses: Array(SHOWDOWN_CARDS).fill(10), submitted_at: "2024-11-15T00:01:00Z" },
      ],
    };
    await act(async () => {
      root!.render(<ShowdownSharedResult round={tiedRound} seatToken="tok-maya" />);
    });
    expect(host.querySelector('[data-testid="showdown-board"] [data-testid="pure-luck-face"]')?.getAttribute("data-pose")).toBe("idle");

    // Spectator who did NOT play (shared link, no viewer_seat / seatToken) -> stays idle
    const spectatorRound: ShowdownSubmittedRoundView = { ...sharedRound, viewer_seat: 0 };
    await act(async () => {
      root!.render(<ShowdownSharedResult round={spectatorRound} seatToken="" />);
    });
    expect(host.querySelector('[data-testid="showdown-board"] [data-testid="pure-luck-face"]')?.getAttribute("data-pose")).toBe("idle");
  });
});
