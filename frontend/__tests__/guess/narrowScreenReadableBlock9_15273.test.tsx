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

const mockSetConsent = jest.fn();

jest.mock("@/components/Analytics/AnalyticsProvider", () => ({
  useAnalyticsContext: () => ({
    showConsentBanner: true,
    setConsent: mockSetConsent,
    dismissBanner: jest.fn(),
    track: jest.fn(),
  }),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import { LineChart } from "@/app/guess/GameCharts";
import StartPageClient from "@/app/guess/start/StartPageClient";
import ConsentBanner from "@/components/Analytics/ConsentBanner";
import { emptyEntry } from "@/lib/guess/engine";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function makeFixturePack(): GamePack {
  const cards = Array.from({ length: 15 }, (_, i) => ({
    id: `fx-b9-${i + 1}`,
    kind: "side" as const,
    flavor: "side" as const,
    ours: false,
    topic: "Local",
    emoji: "⛴️",
    extras: ["🌊", "🔔"],
    prompt: `Harbor ferry schedule card ${i + 1} holds above 50%`,
    short: `Ferry ${i + 1}`,
    context: `Made-up ferry context ${i + 1}.`,
    answer: 75,
  }));
  return {
    id: "2024-11-15-fx-block9",
    code: "fxB9",
    asOf: "Nov 15, 2024",
    perRound: 5,
    steps: [
      { name: "Easy", how: "Tap" },
      { name: "Medium", how: "Tap" },
      { name: "Hard", how: "Tap" },
    ],
    coinTaps: Array(15).fill(1),
    topics: ["Local"],
    cards,
  };
}

async function flushUi(rounds = 3): Promise<void> {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

describe("#15273 Block 9 — narrow-screen readable names, legends, actions, and consent banner", () => {
  let host: HTMLDivElement | null = null;
  let root: Root | null = null;
  const origFetch = globalThis.fetch;
  const origScrollTo = window.scrollTo;

  beforeEach(() => {
    window.localStorage.clear();
    saveBetCheckAnswer("no");
    mockSetConsent.mockReset();
    window.scrollTo = jest.fn();
    globalThis.fetch = (async () =>
      ({
        ok: true,
        status: 200,
        json: async () => ({ entries: [], total_count: 0, page: 1, page_size: 20, total_pages: 1, me: null }),
      }) as unknown as Response) as typeof fetch;
    host = document.createElement("div");
    document.body.appendChild(host);
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host?.remove();
    host = null;
    globalThis.fetch = origFetch;
    window.scrollTo = origScrollTo;
  });

  it("renders full long player name in the sticky board without truncation, keeps ordinary 3+ chips as pills, and removes active:scale-95 on primary/board actions", async () => {
    const pack = makeFixturePack();
    const longName = "Alexandria-Jones";
    const entry = emptyEntry(pack, longName, "here");
    entry.guesses[0] = 65;
    entry.times[0] = 4;
    const shortEntry = emptyEntry(pack, "Devon", "here");
    shortEntry.guesses[0] = 75;
    shortEntry.times[0] = 3;
    saveGame({
      packId: pack.id,
      phase: "play",
      index: 1,
      turn: 0,
      here: [entry, shortEntry],
      link: [],
    });

    root = createRoot(host!);
    await act(async () => {
      root!.render(<ChanceGame pack={pack} isToday />);
    });
    await flushUi();

    const carryOn = host!.querySelector('[data-testid="carry-on"]') as HTMLButtonElement | null;
    if (carryOn) {
      await act(async () => {
        carryOn.click();
      });
      await flushUi();
    }

    const board = host!.querySelector('[data-testid="board"]') as HTMLElement | null;
    expect(board).not.toBeNull();
    expect(board!.className).toContain("flex-wrap");
    expect(board!.textContent).toContain(longName);
    expect(board!.textContent).toContain("Devon");

    const nameSpan = Array.from(board!.querySelectorAll("span")).find(
      (el) => el.children.length === 0 && el.textContent?.trim() === longName,
    );
    expect(nameSpan).toBeDefined();
    expect(nameSpan!.className).not.toContain("max-w-[84px]");
    expect(nameSpan!.className).not.toContain("truncate");
    expect(nameSpan!.className).toContain("[overflow-wrap:anywhere]");
    expect(board!.querySelectorAll(".truncate").length).toBe(0);

    const devonBtn = Array.from(board!.querySelectorAll("button")).find((el) => el.textContent?.includes("Devon"));
    expect(devonBtn).toBeDefined();
    expect(devonBtn!.className).toContain("rounded-full");

    const lockBtn = host!.querySelector('[data-testid="lock-button"]') as HTMLElement | null;
    expect(lockBtn).not.toBeNull();
    expect(lockBtn!.className).not.toContain("active:scale-95");

    const boardChip = host!.querySelector('[data-testid="board-chip-toggle"]') as HTMLElement | null;
    expect(boardChip).not.toBeNull();
    expect(boardChip!.className).not.toContain("active:scale-95");
  });

  it("keeps inline SVG end labels for ordinary short names and switches to chart-legend without truncation when any name exceeds 11 chars", async () => {
    const shortRoot = createRoot(host!);
    await act(async () => {
      shortRoot.render(
        <LineChart
          title="Points"
          series={[
            { name: "Maya", values: [0, 82], color: "text-accent-brand", dashed: false },
            { name: "Pure Luck", values: [0, 54], color: "text-text-secondary", dashed: true },
          ]}
          yMax={100}
          yLabel={(v) => String(v)}
          roundAt={5}
        />,
      );
    });

    expect(host!.querySelector('[data-testid="chart-legend"]')).toBeNull();
    const shortSvgTexts = Array.from(host!.querySelectorAll("svg text")).map((el) => el.textContent ?? "");
    expect(shortSvgTexts).toContain("Maya 82");
    expect(shortSvgTexts).toContain("Pure Luck 54");
    await act(async () => {
      shortRoot.unmount();
    });

    const longName = "Alexandria-Montgomery";
    root = createRoot(host!);
    await act(async () => {
      root!.render(
        <LineChart
          title="Points"
          series={[
            { name: longName, values: [0, 82], color: "text-accent-brand", dashed: false },
            { name: "Pure Luck", values: [0, 54], color: "text-text-secondary", dashed: true },
          ]}
          yMax={100}
          yLabel={(v) => String(v)}
          roundAt={5}
        />,
      );
    });

    const legend = host!.querySelector('[data-testid="chart-legend"]') as HTMLElement | null;
    expect(legend).not.toBeNull();
    expect(legend!.textContent).toContain(`${longName} 82`);
    expect(legend!.textContent).toContain("Pure Luck 54");
    expect(host!.querySelectorAll("svg text").length).toBeGreaterThan(0);
    const svgTexts = Array.from(host!.querySelectorAll("svg text")).map((el) => el.textContent ?? "");
    expect(svgTexts.some((t) => t.endsWith("…"))).toBe(false);
  });

  it("removes active:scale-95 from StartPageClient primary actions", async () => {
    root = createRoot(host!);
    await act(async () => {
      root!.render(<StartPageClient examples={[]} />);
    });
    await flushUi();

    const controls = Array.from(host!.querySelectorAll("a, button"));
    expect(controls.length).toBeGreaterThan(0);
    for (const control of controls) {
      expect(control.className).not.toContain("active:scale-95");
    }
  });

  it("keeps ConsentBanner buttons and details toggle wrapping and reachable without whitespace-nowrap lock-in", async () => {
    root = createRoot(host!);
    await act(async () => {
      root!.render(<ConsentBanner />);
    });

    const banner = host!.querySelector('[data-testid="consent-banner"]') as HTMLElement | null;
    expect(banner).not.toBeNull();
    const heading = banner!.querySelector("h3") as HTMLElement | null;
    expect(heading?.className).toContain("break-words");
    expect(heading?.className).not.toContain("whitespace-nowrap");

    const textCol = banner!.querySelector(".min-w-fit.max-w-full") as HTMLElement | null;
    expect(textCol).not.toBeNull();

    const detailsToggle = banner!.querySelector('[data-testid="consent-mobile-details-toggle"]') as HTMLButtonElement | null;
    expect(detailsToggle).not.toBeNull();
    expect(detailsToggle!.className).not.toContain("whitespace-nowrap");

    const buttons = Array.from(banner!.querySelectorAll("button"));
    const decline = buttons.find((b) => b.textContent?.trim() === "Decline");
    const accept = buttons.find((b) => b.textContent?.trim() === "Accept");
    expect(decline).toBeDefined();
    expect(accept).toBeDefined();
    expect(decline!.className).not.toContain("whitespace-nowrap");
    expect(accept!.className).not.toContain("whitespace-nowrap");

    await act(async () => {
      detailsToggle!.click();
    });
    expect(detailsToggle!.getAttribute("aria-expanded")).toBe("true");
  });
});
