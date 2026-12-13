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
import GuessPageClient from "@/app/guess/GuessPageClient";
import GuessPage, { revalidate as guessPageRevalidate } from "@/app/guess/page";
import GuessSharePage from "@/app/guess/shared/page";
import StartPageClient from "@/app/guess/start/StartPageClient";
import StartPage, { revalidate as startPageRevalidate } from "@/app/guess/start/page";
import { LATEST_PACK } from "@/lib/guess/packs";
import {
  FIRST_SCREEN_EXAMPLES_REVALIDATE_S,
  allFirstScreenExamplesHaveEmoji,
  normalizeFirstScreenExamples,
  type GuessFirstScreenExample,
} from "@/lib/guess/examples";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const THREE_WITH_EMOJI: GuessFirstScreenExample[] = [
  { percent: 18, clause: "the Harbor Gulls win the 2027 cup", emoji: "🏒" },
  { percent: 27, clause: "North Shore adds a new winter rail line before 2028", emoji: "📉" },
  {
    percent: 44,
    clause: "Golden Pine wins Best Feature at the 2027 Pacific Film Festival even after a late theater run",
    emoji: "🎬",
  },
];

const THREE_WITHOUT_EMOJI: GuessFirstScreenExample[] = [
  { percent: 18, clause: "the Harbor Gulls win the 2027 cup" },
  { percent: 27, clause: "North Shore adds a new winter rail line before 2028" },
  { percent: 44, clause: "Golden Pine wins Best Feature at the 2027 Pacific Film Festival" },
];

const TWO_OF_THREE_EMOJI: GuessFirstScreenExample[] = [
  { percent: 18, clause: "the Harbor Gulls win the 2027 cup", emoji: "🏒" },
  { percent: 27, clause: "North Shore adds a new winter rail line before 2028" },
  { percent: 44, clause: "Golden Pine wins Best Feature at the 2027 Pacific Film Festival", emoji: "🎬" },
];

describe("709: D and B first screen (#15061 updated)", () => {
  const origFetch = globalThis.fetch;
  let container: HTMLDivElement | null = null;
  let root: Root | null = null;

  beforeEach(() => {
    window.localStorage.clear();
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
  });

  it("renders all 7 parts cleanly on /guess/start and /guess home via one shared component", async () => {
    root = createRoot(container!);
    await act(async () => {
      root!.render(<StartPageClient examples={THREE_WITH_EMOJI} />);
    });

    const identity = container!.querySelector('[data-testid="first-screen-identity"]')!;
    const notGamblingRow = container!.querySelector('[data-testid="identity-row-not-gambling"]')!;
    const notMarketRow = container!.querySelector('[data-testid="identity-row-not-market"]')!;
    const guessingRow = container!.querySelector('[data-testid="identity-row-guessing-game"]')!;
    const tagline = container!.querySelector<HTMLElement>('[data-testid="start-tagline"]')!;
    const card = container!.querySelector<HTMLElement>('[data-testid="start-examples"]')!;
    const noBet = container!.querySelector('[data-testid="start-not-betting"]')!;

    expect(identity).not.toBeNull();
    // Screen readers hear "Not gambling" and "Not a prediction market"; marks/struck words are aria-hidden.
    expect(notGamblingRow.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true");
    expect(notGamblingRow.querySelector(".line-through")).toBeNull();
    expect(notGamblingRow.querySelector('[data-testid="identity-word"][aria-hidden="true"]')?.textContent).toBe("Gambling");
    expect(notGamblingRow.querySelector('[data-testid="identity-word"][aria-hidden="true"]')?.className).toContain("text-lg");
    expect(notGamblingRow.querySelector('[data-testid="identity-strike-line"]')?.className).toContain("bg-accent-danger");
    expect(notGamblingRow.querySelector(".sr-only")?.textContent).toBe("Not gambling");

    expect(notMarketRow.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true");
    expect(notMarketRow.querySelector(".line-through")).toBeNull();
    expect(notMarketRow.querySelector('[data-testid="identity-word"][aria-hidden="true"]')?.textContent).toBe("A prediction market");
    expect(notMarketRow.querySelector('[data-testid="identity-word"][aria-hidden="true"]')?.className).toContain("text-lg");
    expect(notMarketRow.querySelector('[data-testid="identity-strike-line"]')?.className).toContain("bg-accent-danger");
    expect(notMarketRow.querySelector(".sr-only")?.textContent).toBe("Not a prediction market");

    expect(guessingRow.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true");
    expect(guessingRow.textContent).toBe("A free daily guessing game");
    expect(guessingRow.querySelector(".text-xl.font-black")).not.toBeNull();

    expect(tagline.textContent).toBe(
      "Guess what the world thinks will happen. Beat Pure Luck, then beat the people you know.",
    );
    expect(tagline.textContent).not.toContain("Just for fun");
    expect(tagline.className).toContain("text-lg");
    expect(tagline.className).toContain("font-normal");
    expect(tagline.className).toContain("text-text-primary");
    expect(tagline.className).toContain("text-balance");

    expect(card).not.toBeNull();
    expect(card.textContent).toContain("The world thinks there's…");
    expect(container!.querySelector('[data-testid="start-example-symbol-0"]')?.textContent).toBe("🏒");
    expect(container!.querySelector('[data-testid="start-example-symbol-1"]')?.textContent).toBe("📉");
    expect(container!.querySelector('[data-testid="start-example-symbol-2"]')?.textContent).toBe("🎬");
    expect(container!.querySelector('[data-testid="start-example-percent-0"]')?.textContent).toBe("18%");
    expect(container!.querySelector('[data-testid="start-example-percent-0"]')?.className).toContain("tabular-nums");
    expect(container!.querySelector('[data-testid="start-example-row-2"]')?.textContent).toContain(
      "chance that Golden Pine wins Best Feature at the 2027 Pacific Film Festival even after a late theater run",
    );
    expect(container!.querySelector('[data-testid="start-example-row-2"] .text-base')).not.toBeNull();
    expect(container!.querySelector('[data-testid="start-example-row-2"]')?.innerHTML).not.toContain("truncate");
    expect(noBet.textContent).toBe("Nothing to bet, nothing to buy.");

    // Exact document order: identity -> tagline -> examples card -> not-betting
    expect((identity.compareDocumentPosition(tagline) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0).toBe(true);
    expect((tagline.compareDocumentPosition(card) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0).toBe(true);
    expect((card.compareDocumentPosition(noBet) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0).toBe(true);

    // Same shared component on ChanceGame home start state
    await act(async () => {
      root!.render(
        <ChanceGame pack={LATEST_PACK} isLegacyPack={false} isToday={true} examples={THREE_WITH_EMOJI} />,
      );
    });
    expect(container!.querySelector('[data-testid="identity-row-not-gambling"] .sr-only')?.textContent).toBe(
      "Not gambling",
    );
    expect(container!.querySelector('[data-testid="home-tagline"]')?.textContent).toBe(
      "Guess what the world thinks will happen. Beat Pure Luck, then beat the people you know.",
    );
    expect(container!.querySelector('[data-testid="start-examples"]')?.textContent).toContain(
      "The world thinks there's…",
    );
    expect(container!.querySelector('[data-testid="home-not-betting"]')?.textContent).toBe(
      "Nothing to bet, nothing to buy.",
    );
  });

  it("draws the symbol column only when all three examples carry a symbol", async () => {
    root = createRoot(container!);

    for (const list of [TWO_OF_THREE_EMOJI, THREE_WITHOUT_EMOJI]) {
      await act(async () => {
        root!.render(<StartPageClient examples={list} />);
      });
      expect(allFirstScreenExamplesHaveEmoji(list)).toBe(false);
      expect(container!.querySelector('[data-testid="start-examples"]')).not.toBeNull();
      expect(container!.querySelector('[data-testid="start-example-row-0"]')).not.toBeNull();
      expect(container!.querySelector('[data-testid="start-example-row-1"]')).not.toBeNull();
      expect(container!.querySelector('[data-testid="start-example-row-2"]')).not.toBeNull();
      expect(container!.querySelector('[data-testid="start-example-symbol-0"]')).toBeNull();
      expect(container!.querySelector('[data-testid="start-example-symbol-1"]')).toBeNull();
      expect(container!.querySelector('[data-testid="start-example-symbol-2"]')).toBeNull();
    }
  });

  it("renders no card and no gap when examples are empty, partial (1-2), or carry 0/100/2/98 percents", async () => {
    const cases: GuessFirstScreenExample[][] = [
      [],
      THREE_WITH_EMOJI.slice(0, 1),
      THREE_WITH_EMOJI.slice(0, 2),
      [{ percent: 0, clause: "a", emoji: "🏒" }, THREE_WITH_EMOJI[1], THREE_WITH_EMOJI[2]],
      [{ percent: 2, clause: "a", emoji: "🏒" }, THREE_WITH_EMOJI[1], THREE_WITH_EMOJI[2]],
      [{ percent: 98, clause: "a", emoji: "🏒" }, THREE_WITH_EMOJI[1], THREE_WITH_EMOJI[2]],
      [{ percent: 100, clause: "a", emoji: "🏒" }, THREE_WITH_EMOJI[1], THREE_WITH_EMOJI[2]],
    ];

    root = createRoot(container!);
    for (const list of cases) {
      await act(async () => {
        root!.render(<StartPageClient examples={list} />);
      });
      expect(container!.querySelector('[data-testid="start-examples"]')).toBeNull();
      expect(container!.textContent).not.toContain("The world thinks there's");
      expect(normalizeFirstScreenExamples(list)).toEqual([]);
    }
  });

  it("server-renders /guess/start with 10-minute revalidation and optional emoji symbols in first paint", async () => {
    expect(startPageRevalidate).toBe(FIRST_SCREEN_EXAMPLES_REVALIDATE_S);
    expect(startPageRevalidate).toBe(600);

    globalThis.fetch = jest.fn(async (url: string | URL | Request, init?: RequestInit) => {
      expect(String(url)).toContain("/api/guess/examples");
      expect((init as { next?: { revalidate?: number } } | undefined)?.next?.revalidate).toBe(600);
      return {
        ok: true,
        status: 200,
        json: async () => ({ examples: THREE_WITH_EMOJI }),
      } as unknown as Response;
    }) as typeof fetch;

    const el = await StartPage();
    root = createRoot(container!);
    await act(async () => {
      root!.render(el);
    });
    const card = container!.querySelector('[data-testid="start-examples"]');
    expect(card).not.toBeNull();
    expect(card?.textContent).toContain("The world thinks there's…");
    expect(card?.textContent).toContain("18%chance that the Harbor Gulls win the 2027 cup");
    expect(container!.querySelector('[data-testid="start-example-symbol-0"]')?.textContent).toBe("🏒");
  });

  it("hands 10-minute server examples into /guess and renders the card on first paint with zero browser examples fetch", async () => {
    expect(guessPageRevalidate).toBe(600);

    const serverFetchMock = jest.fn(async (url: string | URL | Request, init?: RequestInit) => {
      expect(String(url)).toContain("/api/guess/examples");
      expect((init as { next?: { revalidate?: number } } | undefined)?.next?.revalidate).toBe(600);
      return {
        ok: true,
        status: 200,
        json: async () => ({ examples: THREE_WITH_EMOJI }),
      } as unknown as Response;
    });
    globalThis.fetch = serverFetchMock as typeof fetch;

    const pageEl = (await GuessPage()) as React.ReactElement<{ initialExamples?: GuessFirstScreenExample[] }>;
    expect(pageEl.type).toBe(GuessPageClient);
    expect(pageEl.props.initialExamples).toEqual(THREE_WITH_EMOJI);

    const sharePageEl = (await GuessSharePage()) as React.ReactElement<{
      initialExamples?: GuessFirstScreenExample[];
    }>;
    expect(sharePageEl.type).toBe(GuessPageClient);
    expect(sharePageEl.props.initialExamples).toEqual(THREE_WITH_EMOJI);

    // Mount ChanceGame's start state in the browser with a strict fetch guard: no client fetch to /api/guess/examples.
    const browserUrls: string[] = [];
    const browserFetchSpy = jest.fn(async (url: string | URL | Request) => {
      browserUrls.push(String(url));
      return { ok: false, status: 404, json: async () => ({}) } as unknown as Response;
    });
    globalThis.fetch = browserFetchSpy as unknown as typeof fetch;

    root = createRoot(container!);
    await act(async () => {
      root!.render(
        <ChanceGame
          pack={LATEST_PACK}
          isLegacyPack={false}
          isToday={true}
          examples={pageEl.props.initialExamples}
        />,
      );
    });

    const card = container!.querySelector('[data-testid="start-examples"]');
    expect(card).not.toBeNull();
    expect(card?.textContent).toContain("The world thinks there's…");
    expect(card?.textContent).toContain("18%chance that the Harbor Gulls win the 2027 cup");
    expect(browserUrls.some((url) => url.includes("/api/guess/examples"))).toBe(false);
  });

  it("pins both start buttons above the mobile tab bar and privacy banner on phone viewports without overflowing containers (Call 229)", async () => {
    root = createRoot(container!);

    await act(async () => {
      root!.render(<StartPageClient examples={THREE_WITH_EMOJI} />);
    });
    const startTodaySticky = container!.querySelector<HTMLElement>('[data-testid="start-today-sticky"]');
    expect(startTodaySticky).not.toBeNull();
    expect(startTodaySticky?.className).toContain("sticky");
    expect(startTodaySticky?.className).toContain("bottom-[calc(57px+env(safe-area-inset-bottom)+var(--consent-banner-height,0px))]");
    expect(startTodaySticky?.className).toContain("z-40");
    expect(startTodaySticky?.className).toContain("md:static");
    expect(startTodaySticky?.querySelector('[data-testid="start-today"]')).not.toBeNull();

    await act(async () => {
      root!.render(
        <ChanceGame pack={LATEST_PACK} isLegacyPack={false} isToday={true} examples={THREE_WITH_EMOJI} />,
      );
    });
    const startButtonSticky = container!.querySelector<HTMLElement>('[data-testid="start-button-sticky"]');
    expect(startButtonSticky).not.toBeNull();
    expect(startButtonSticky?.className).toContain("sticky");
    expect(startButtonSticky?.className).toContain("bottom-[calc(57px+env(safe-area-inset-bottom)+var(--consent-banner-height,0px))]");
    expect(startButtonSticky?.className).toContain("z-40");
    expect(startButtonSticky?.className).toContain("md:static");
    expect(startButtonSticky?.querySelector('[data-testid="start-button"]')).not.toBeNull();

    // No ancestor between the sticky CTA and the document container uses overflow-hidden/clip that would defeat sticky.
    let parent: HTMLElement | null = startButtonSticky?.parentElement ?? null;
    while (parent && parent !== document.body) {
      expect(parent.className).not.toMatch(/\boverflow-(hidden|clip|auto|scroll)\b/);
      parent = parent.parentElement;
    }

    // At phone (390) and tablet (820) widths, display:contents promotes start-state blocks directly into
    // guess-home-container, so guess-home-container uses flex-col + gap-4 (16px) below lg and switches to
    // block + space-y-6 (24px) at desktop lg (1280) alongside lg:space-y-4 inside the 7-column panel stack.
    const homeContainer = container!.querySelector<HTMLElement>('[data-testid="guess-home-container"]');
    expect(homeContainer?.className).toContain("flex-col");
    expect(homeContainer?.className).toContain("gap-4");
    expect(homeContainer?.className).toContain("lg:block");
    expect(homeContainer?.className).toContain("lg:space-y-6");
    const leftCol = startButtonSticky?.parentElement;
    expect(leftCol?.className).toContain("contents");
    expect(leftCol?.className).toContain("lg:block");
    expect(leftCol?.className).toContain("lg:space-y-4");
    const gridWrapper = leftCol?.parentElement;
    expect(gridWrapper?.className).toContain("contents");
    expect(gridWrapper?.className).toContain("lg:grid");
  });
});
