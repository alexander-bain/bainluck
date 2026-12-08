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
import StartPage, { revalidate as startPageRevalidate } from "@/app/guess/start/page";
import {
  FIRST_SCREEN_EXAMPLES_REVALIDATE_S,
  articleForPercent,
  formatFirstScreenExamplesSentence,
  normalizeFirstScreenExamples,
  type GuessFirstScreenExample,
} from "@/lib/guess/examples";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const THREE_LIVE: GuessFirstScreenExample[] = [
  { percent: 7, clause: "the Celtics win the 2027 NBA Finals" },
  { percent: 28, clause: "SpaceX lands something on Mars before 2030" },
  { percent: 43, clause: "The Odyssey wins Best Picture at the 2027 Oscars" },
];

describe("#15061 first-screen live examples (695: A)", () => {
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

  it("renders the three live examples in the owner's form under 'Just for fun' and above 'Nothing to bet, nothing to buy.' in regular main ink", async () => {
    root = createRoot(container!);
    await act(async () => {
      root!.render(<StartPageClient examples={THREE_LIVE} />);
    });

    const tagline = container!.querySelector('[data-testid="start-tagline"]')!;
    const examplesEl = container!.querySelector<HTMLElement>('[data-testid="start-examples"]')!;
    const noBet = container!.querySelector('[data-testid="start-not-betting"]')!;

    expect(examplesEl).not.toBeNull();
    expect(examplesEl.textContent).toBe(
      "The world thinks there's a 7% chance that the Celtics win the 2027 NBA Finals, a 28% chance that SpaceX lands something on Mars before 2030, and a 43% chance that The Odyssey wins Best Picture at the 2027 Oscars.",
    );
    expect(examplesEl.className).toContain("text-text-primary");
    expect(examplesEl.className).toContain("font-normal");
    expect(examplesEl.className).not.toContain("font-bold");
    expect(examplesEl.className).not.toContain("font-black");
    expect((tagline.compareDocumentPosition(examplesEl) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0).toBe(true);
    expect((examplesEl.compareDocumentPosition(noBet) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0).toBe(true);
  });

  it("says 'an' before a number that starts with a vowel sound (8, 11, 18, the eighties) and 'a' before every other", () => {
    const an = [8, 11, 18, 80, 81, 85, 89];
    for (let percent = 1; percent <= 99; percent += 1) {
      expect(articleForPercent(percent)).toBe(an.includes(percent) || (percent >= 80 && percent <= 89) ? "an" : "a");
    }
    expect(
      formatFirstScreenExamplesSentence([
        { percent: 18, clause: "the Harbor Gulls win the 2027 cup" },
        { percent: 27, clause: "a crewed ship lands on the Moon before 2028" },
        { percent: 84, clause: "Maya Okafor wins best director at the 2027 awards" },
      ]),
    ).toBe(
      "The world thinks there's an 18% chance that the Harbor Gulls win the 2027 cup, a 27% chance that a crewed ship lands on the Moon before 2028, and an 84% chance that Maya Okafor wins best director at the 2027 awards.",
    );
    expect(formatFirstScreenExamplesSentence(THREE_LIVE)).not.toMatch(/\ba (8|11|18|8\d)%/);
  });

  it("renders no sentence and no gap when examples are empty, partial (1-2), or carry 0/100/2/98 percents", async () => {
    const cases: GuessFirstScreenExample[][] = [
      [],
      THREE_LIVE.slice(0, 1),
      THREE_LIVE.slice(0, 2),
      [{ percent: 0, clause: "a" }, THREE_LIVE[1], THREE_LIVE[2]],
      [{ percent: 2, clause: "a" }, THREE_LIVE[1], THREE_LIVE[2]],
      [{ percent: 98, clause: "a" }, THREE_LIVE[1], THREE_LIVE[2]],
      [{ percent: 100, clause: "a" }, THREE_LIVE[1], THREE_LIVE[2]],
    ];

    root = createRoot(container!);
    for (const list of cases) {
      await act(async () => {
        root!.render(<StartPageClient examples={list} />);
      });
      expect(container!.querySelector('[data-testid="start-examples"]')).toBeNull();
      expect(container!.textContent).not.toContain("The world thinks there's");
      expect(normalizeFirstScreenExamples(list)).toEqual([]);
      expect(formatFirstScreenExamplesSentence(list)).toBeNull();
    }
  });

  it("server-renders /guess/start with 10-minute revalidation so the sentence is in first paint", async () => {
    expect(startPageRevalidate).toBe(FIRST_SCREEN_EXAMPLES_REVALIDATE_S);
    expect(startPageRevalidate).toBe(600);

    globalThis.fetch = jest.fn(async (url: string | URL | Request, init?: RequestInit) => {
      expect(String(url)).toContain("/api/guess/examples");
      expect((init as { next?: { revalidate?: number } } | undefined)?.next?.revalidate).toBe(600);
      return {
        ok: true,
        status: 200,
        json: async () => ({ examples: THREE_LIVE }),
      } as unknown as Response;
    }) as typeof fetch;

    const el = await StartPage();
    root = createRoot(container!);
    await act(async () => {
      root!.render(el);
    });
    expect(container!.querySelector('[data-testid="start-examples"]')?.textContent).toBe(
      "The world thinks there's a 7% chance that the Celtics win the 2027 NBA Finals, a 28% chance that SpaceX lands something on Mars before 2030, and a 43% chance that The Odyssey wins Best Picture at the 2027 Oscars.",
    );
  });
});
