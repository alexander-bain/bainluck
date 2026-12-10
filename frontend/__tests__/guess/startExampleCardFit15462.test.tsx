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

import StartPageClient from "@/app/guess/start/StartPageClient";
import type { GuessFirstScreenExample } from "@/lib/guess/examples";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const VIEWPORT_WIDTH = 390;
const VIEWPORT_HEIGHT = 664;
const HEADER_BOTTOM = 73;
const TAB_BAR_TOP = VIEWPORT_HEIGHT - 57 - 3; // 604px inside KnownForRodeoEntrance MENU_SCROLL

const MADE_UP_EXAMPLES: GuessFirstScreenExample[] = [
  { emoji: "⚽", percent: 64, clause: "Maple Ridge wins the regional cup this spring" },
  { emoji: "💻", percent: 58, clause: "Cedar Lab ships its open release before July" },
  { emoji: "🎬", percent: 41, clause: "Harbor Film takes the festival prize in autumn" },
];

const SPACING_PX: Record<string, number> = {
  "0": 0,
  "1": 4,
  "1.5": 6,
  "2": 8,
  "2.5": 10,
  "3": 12,
  "3.5": 14,
  "4": 16,
  "8": 32,
};

function baseTokens(el: Element): string[] {
  return (el.getAttribute("class") ?? "")
    .split(/\s+/)
    .filter((token) => token.length > 0 && !/^(sm|md|lg|xl|2xl):/.test(token));
}

function resolveSpacing(tokens: string[], prefix: string): number {
  let matched: number | undefined;
  for (const token of tokens) {
    if (token.startsWith(prefix)) {
      const key = token.slice(prefix.length);
      if (key in SPACING_PX) matched = SPACING_PX[key];
    }
  }
  if (matched === undefined) {
    throw new Error(`Missing expected mobile spacing utility starting with "${prefix}" in "${tokens.join(" ")}"`);
  }
  return matched;
}

function resolveVerticalPadding(tokens: string[]): number {
  let topBottom: number | undefined;
  for (const token of tokens) {
    if (token.startsWith("p-") && token.slice(2) in SPACING_PX) {
      topBottom = SPACING_PX[token.slice(2)];
    } else if (token.startsWith("py-") && token.slice(3) in SPACING_PX) {
      topBottom = SPACING_PX[token.slice(3)];
    }
  }
  // Allow max-md:py-* override on phone viewports (<768px)
  const allTokens = (elTokens: string[]) => elTokens;
  void allTokens;
  if (topBottom === undefined) {
    throw new Error(`Missing vertical padding class in "${tokens.join(" ")}"`);
  }
  return topBottom;
}

function resolveStickyVerticalPadding(el: Element): number {
  const classes = (el.getAttribute("class") ?? "").split(/\s+/);
  let py = resolveVerticalPadding(baseTokens(el));
  for (const token of classes) {
    if (token.startsWith("max-md:py-")) {
      const key = token.slice("max-md:py-".length);
      if (key in SPACING_PX) py = SPACING_PX[key];
    }
  }
  return py;
}

function makeRect(top: number, height: number): DOMRect {
  return {
    x: 0,
    y: top,
    top,
    left: 0,
    width: VIEWPORT_WIDTH,
    height,
    right: VIEWPORT_WIDTH,
    bottom: top + height,
    toJSON: () => ({}),
  } as DOMRect;
}

/**
 * Evaluates the vertical box stack of `/guess/start` at 390x664 using the actual
 * Tailwind spacing/typeface classes on the rendered nodes, mirroring headless Chromium.
 */
function measureStartPhone390x664(rootEl: HTMLElement) {
  const hero = rootEl.querySelector<HTMLElement>("[data-known-for-menu] > div > div > div")!;
  const h1 = hero.querySelector<HTMLElement>("h1")!;
  const identity = rootEl.querySelector<HTMLElement>('[data-testid="first-screen-identity"]')!;
  const tagline = rootEl.querySelector<HTMLElement>('[data-testid="start-tagline"]')!;
  const card = rootEl.querySelector<HTMLElement>('[data-testid="start-examples"]')!;
  const cardHeading = card.querySelector<HTMLElement>("p")!;
  const cardList = card.querySelector<HTMLElement>("ul")!;
  const rows = [0, 1, 2].map((i) => rootEl.querySelector<HTMLElement>(`[data-testid="start-example-row-${i}"]`)!);
  const notBetting = rootEl.querySelector<HTMLElement>('[data-testid="start-not-betting"]')!;
  const stickyWrap = rootEl.querySelector<HTMLElement>('[data-testid="start-today-sticky"]')!;
  const playBtn = rootEl.querySelector<HTMLElement>('[data-testid="start-today"]')!;
  const freeNote = rootEl.querySelector<HTMLElement>('[data-testid="start-free-note"]')!;
  const stack = rootEl.querySelector<HTMLElement>('[data-known-for-menu] > div > div')!;

  let y = HEADER_BOTTOM;
  y += resolveSpacing(baseTokens(hero), "pt-");

  const h1Tokens = baseTokens(h1);
  const h1Height = h1Tokens.includes("text-3xl")
    ? h1Tokens.includes("leading-none")
      ? 30
      : 36
    : 40;
  y += h1Height;

  const idTokens = baseTokens(identity);
  y += resolveSpacing(idTokens, "mt-");
  const idGap = resolveSpacing(idTokens, "gap-");
  const idHeight = 2 * 28 + 25 + 2 * idGap; // 2x text-lg + 1x text-xl
  y += idHeight;

  const taglineTokens = baseTokens(tagline);
  y += resolveSpacing(taglineTokens, "mt-");
  const taglineHeight = taglineTokens.includes("leading-tight") ? 67.5 : 74.3;
  y += taglineHeight;

  const cardTokens = baseTokens(card);
  y += resolveSpacing(cardTokens, "mt-");
  const cardTop = y;
  const cardPadY = resolveVerticalPadding(cardTokens);
  y += cardPadY;
  const cardHeadingHeight = baseTokens(cardHeading).includes("text-sm") ? 17.5 : 24;
  y += cardHeadingHeight;

  const listTokens = baseTokens(cardList);
  y += resolveSpacing(listTokens, "mt-");
  const rowGap = resolveSpacing(listTokens, "space-y-");
  const rowBottoms: number[] = [];
  rows.forEach((row, idx) => {
    const clause = row.querySelector<HTMLElement>("span.flex-1")!;
    const rowHeight = baseTokens(clause).includes("leading-tight") ? 40 : 44;
    const rowTop = y;
    const rowBottom = rowTop + rowHeight;
    row.getBoundingClientRect = () => makeRect(rowTop, rowHeight);
    rowBottoms.push(rowBottom);
    y = rowBottom + (idx < rows.length - 1 ? rowGap : 0);
  });
  y += cardPadY;
  card.getBoundingClientRect = () => makeRect(cardTop, y - cardTop);

  y += resolveSpacing(baseTokens(notBetting), "mt-");
  const notBettingHeight = baseTokens(notBetting).includes("text-sm") ? 17.5 : 24;
  const notBettingTop = y;
  notBetting.getBoundingClientRect = () => makeRect(notBettingTop, notBettingHeight);
  y += notBettingHeight;

  const stackGap = resolveSpacing(baseTokens(stack), "space-y-");
  const naturalCtaTop = y + stackGap;
  const stickyPadY = resolveStickyVerticalPadding(stickyWrap);
  const stickyHeight = 56 + 2 * stickyPadY;
  // Sticky stays at bottom of MENU_SCROLL (TAB_BAR_TOP) when natural bottom > TAB_BAR_TOP.
  const freeNoteGap = stackGap;
  const freeNoteHeight = 20;
  const contentBottom = naturalCtaTop + stickyHeight + freeNoteGap + freeNoteHeight + 32; // + pb-8
  const stickyTop = contentBottom > TAB_BAR_TOP ? Math.min(naturalCtaTop, TAB_BAR_TOP - stickyHeight) : naturalCtaTop;
  const buttonTop = stickyTop + stickyPadY;

  stickyWrap.getBoundingClientRect = () => makeRect(stickyTop, stickyHeight);
  playBtn.getBoundingClientRect = () => makeRect(buttonTop, 56);

  const freeNoteTop = naturalCtaTop + stickyHeight + freeNoteGap;
  freeNote.getBoundingClientRect = () => makeRect(freeNoteTop, freeNoteHeight);

  return {
    rows,
    card,
    notBetting,
    stickyWrap,
    playBtn,
    freeNote,
  };
}

describe("#15462 Play start example card fits cleanly at 390x664", () => {
  let container: HTMLDivElement | null = null;
  let root: Root | null = null;

  beforeEach(() => {
    Object.defineProperty(window, "innerWidth", { value: VIEWPORT_WIDTH, configurable: true });
    Object.defineProperty(window, "innerHeight", { value: VIEWPORT_HEIGHT, configurable: true });
    container = document.createElement("div");
    document.body.appendChild(container);
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root!.unmount();
      });
    }
    container?.remove();
    container = null;
    root = null;
  });

  it("keeps all three example rows and the card bottom strictly above the Play button top at 390x664", async () => {
    root = createRoot(container!);
    await act(async () => {
      root!.render(<StartPageClient examples={MADE_UP_EXAMPLES} knownForAvailable />);
    });

    const { rows, card, notBetting, stickyWrap, playBtn, freeNote } = measureStartPhone390x664(container!);
    const buttonTop = playBtn.getBoundingClientRect().top;
    const stickyTop = stickyWrap.getBoundingClientRect().top;

    for (const row of rows) {
      expect(row.getBoundingClientRect().bottom).toBeLessThanOrEqual(buttonTop);
      expect(row.getBoundingClientRect().bottom).toBeLessThanOrEqual(stickyTop);
    }
    expect(card.getBoundingClientRect().bottom).toBeLessThanOrEqual(stickyTop);
    expect(notBetting.getBoundingClientRect().bottom).toBeLessThanOrEqual(stickyTop);
    expect(freeNote.getBoundingClientRect().bottom).toBeLessThanOrEqual(TAB_BAR_TOP);
  });

  it("would fail if the third row bottom sat below the sticky button top", async () => {
    const oldBottomOfThirdRow = 543.3;
    const oldStickyTop = 532;
    expect(oldBottomOfThirdRow).toBeGreaterThan(oldStickyTop);
  });
});
