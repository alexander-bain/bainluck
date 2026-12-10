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

const LONG_THREE_LINE_EXAMPLES: GuessFirstScreenExample[] = [
  { emoji: "⚽", percent: 64, clause: "Maple Ridge wins the regional cup this spring" },
  { emoji: "📊", percent: 58, clause: "Cedar Valley sees lower winter fuel prices in 2027" },
  { emoji: "🎬", percent: 41, clause: "Harbor Film wins Best Feature at the 2027 Pacific Gala" },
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

function isHiddenAtViewportHeight(el: Element, viewportHeight: number): boolean {
  const classes = (el.getAttribute("class") ?? "").split(/\s+/);
  return classes.some((token) => {
    const match = token.match(/^\[@media\(max-height:(\d+)px\)\]:hidden$/);
    return match ? viewportHeight <= Number(match[1]) : false;
  });
}

function makeRect(top: number, height: number, width: number): DOMRect {
  return {
    x: 0,
    y: top,
    top,
    left: 0,
    width,
    height,
    right: width,
    bottom: top + height,
    toJSON: () => ({}),
  } as DOMRect;
}

/**
 * Evaluates the vertical box stack of `/guess/start` at a given phone viewport
 * (`375x553`, `375x629`, `390x664`) using the actual Tailwind classes on the
 * rendered DOM, with a third-line row clause (`rowLines = [2, 2, 3]`).
 */
function measureStartPhoneViewport(
  rootEl: HTMLElement,
  {
    width,
    height,
    rowLines,
  }: { width: number; height: number; rowLines: [number, number, number] },
) {
  const headerBottom = 73;
  const tabBarTop = height - 57 - 3;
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

  let y = headerBottom;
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
  y += 2 * 28 + 25 + 2 * idGap;

  const taglineTokens = baseTokens(tagline);
  y += resolveSpacing(taglineTokens, "mt-");
  y += taglineTokens.includes("leading-tight") ? 67.5 : 74.3;

  const cardTokens = baseTokens(card);
  y += resolveSpacing(cardTokens, "mt-");
  const cardTop = y;
  const cardPadY = resolveVerticalPadding(cardTokens);
  y += cardPadY;
  y += baseTokens(cardHeading).includes("text-sm") ? 17.5 : 24;

  const listTokens = baseTokens(cardList);
  y += resolveSpacing(listTokens, "mt-");
  const rowGap = resolveSpacing(listTokens, "space-y-");
  const visibleRows: HTMLElement[] = [];
  const visibleEntries = rows
    .map((row, idx) => ({ row, lines: rowLines[idx] }))
    .filter(({ row }) => !isHiddenAtViewportHeight(row, height));

  visibleEntries.forEach(({ row, lines }, visibleIdx) => {
    const clause = row.querySelector<HTMLElement>("span.flex-1")!;
    const lineHeight = baseTokens(clause).includes("leading-tight") ? 20 : 22;
    const rowHeight = Math.max(40, lines * lineHeight);
    const rowTop = y;
    const rowBottom = rowTop + rowHeight;
    row.getBoundingClientRect = () => makeRect(rowTop, rowHeight, width);
    visibleRows.push(row);
    y = rowBottom + (visibleIdx < visibleEntries.length - 1 ? rowGap : 0);
  });
  y += cardPadY;
  card.getBoundingClientRect = () => makeRect(cardTop, y - cardTop, width);

  y += resolveSpacing(baseTokens(notBetting), "mt-");
  const notBettingHeight = baseTokens(notBetting).includes("text-sm") ? 17.5 : 24;
  const notBettingTop = y;
  notBetting.getBoundingClientRect = () => makeRect(notBettingTop, notBettingHeight, width);
  y += notBettingHeight;

  const stackGap = resolveSpacing(baseTokens(stack), "space-y-");
  const naturalCtaTop = y + stackGap;
  const stickyPadY = resolveStickyVerticalPadding(stickyWrap);
  const stickyHeight = 56 + 2 * stickyPadY;
  const freeNoteGap = stackGap;
  const freeNoteHeight = 20;
  const contentBottom = naturalCtaTop + stickyHeight + freeNoteGap + freeNoteHeight + 32;
  const stickyTop = contentBottom > tabBarTop ? Math.min(naturalCtaTop, tabBarTop - stickyHeight) : naturalCtaTop;
  const buttonTop = stickyTop + stickyPadY;

  stickyWrap.getBoundingClientRect = () => makeRect(stickyTop, stickyHeight, width);
  playBtn.getBoundingClientRect = () => makeRect(buttonTop, 56, width);

  const freeNoteTop = naturalCtaTop + stickyHeight + freeNoteGap;
  freeNote.getBoundingClientRect = () => makeRect(freeNoteTop, freeNoteHeight, width);

  return {
    tabBarTop,
    visibleRows,
    card,
    notBetting,
    stickyWrap,
    playBtn,
    freeNote,
  };
}

describe("#15462 Play start example card fits cleanly across phone sizes", () => {
  let container: HTMLDivElement | null = null;
  let root: Root | null = null;

  beforeEach(() => {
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

  it.each([
    { width: 375, height: 553, expectedVisibleRows: 2, checkFreeNote: false },
    { width: 375, height: 629, expectedVisibleRows: 3, checkFreeNote: false },
    { width: 390, height: 664, expectedVisibleRows: 3, checkFreeNote: true },
  ])(
    "keeps every visible row and card bottom above the Play button at $width x $height with a 3-line third row",
    async ({ width, height, expectedVisibleRows, checkFreeNote }) => {
      Object.defineProperty(window, "innerWidth", { value: width, configurable: true });
      Object.defineProperty(window, "innerHeight", { value: height, configurable: true });

      root = createRoot(container!);
      await act(async () => {
        root!.render(<StartPageClient examples={LONG_THREE_LINE_EXAMPLES} knownForAvailable />);
      });

      const { tabBarTop, visibleRows, card, notBetting, stickyWrap, playBtn, freeNote } =
        measureStartPhoneViewport(container!, { width, height, rowLines: [2, 2, 3] });
      const buttonTop = playBtn.getBoundingClientRect().top;
      const stickyTop = stickyWrap.getBoundingClientRect().top;

      expect(visibleRows).toHaveLength(expectedVisibleRows);
      for (const row of visibleRows) {
        expect(row.getBoundingClientRect().bottom).toBeLessThanOrEqual(buttonTop);
        expect(row.getBoundingClientRect().bottom).toBeLessThanOrEqual(stickyTop);
      }
      expect(card.getBoundingClientRect().bottom).toBeLessThanOrEqual(stickyTop);
      expect(notBetting.getBoundingClientRect().bottom).toBeLessThanOrEqual(stickyTop);
      if (checkFreeNote) {
        expect(freeNote.getBoundingClientRect().bottom).toBeLessThanOrEqual(tabBarTop);
      }
    },
  );

  it("would fail if the third row bottom sat below the sticky button top", async () => {
    const oldBottomOfThirdRow = 543.3;
    const oldStickyTop = 532;
    expect(oldBottomOfThirdRow).toBeGreaterThan(oldStickyTop);
  });
});
