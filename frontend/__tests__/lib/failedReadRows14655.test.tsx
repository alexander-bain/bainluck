import "../helpers/minimalDom";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn() }),
}));

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({
    children,
    href,
    ...rest
  }: {
    children: React.ReactNode;
    href: string;
  }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

jest.mock("@/components/Analytics", () => ({
  useAnalyticsContext: () => ({ track: jest.fn() }),
}));

jest.mock("@/components/FuturesChart", () => ({
  FuturesChart: ({
    historyData,
    historyWithheld,
  }: {
    historyData: unknown[];
    historyWithheld?: boolean;
  }) => (
    <div
      data-testid="mock-futures-chart"
      data-count={historyData.length}
      data-withheld={String(Boolean(historyWithheld))}
    />
  ),
}));

jest.mock("@/components/EvolutionView", () => ({
  EvolutionView: ({ marketName }: { marketName: string }) => (
    <div data-testid="mock-evolution-view">{marketName}</div>
  ),
}));

const mockFetchFuturesCategories = jest.fn();
const mockFetchFuturesBrowse = jest.fn();
const mockFetchTypeahead = jest.fn();
const mockFetchTrendingSearches = jest.fn();
const mockFetchFuturesHistory = jest.fn();

jest.mock("@/lib/api", () => ({
  fetchFuturesCategories: (...args: unknown[]) => mockFetchFuturesCategories(...args),
  fetchFuturesBrowse: (...args: unknown[]) => mockFetchFuturesBrowse(...args),
  fetchTypeahead: (...args: unknown[]) => mockFetchTypeahead(...args),
  fetchTrendingSearches: (...args: unknown[]) => mockFetchTrendingSearches(...args),
  fetchFuturesHistory: (...args: unknown[]) => mockFetchFuturesHistory(...args),
  formatProbability: (p: number | null | undefined) =>
    p == null ? "-" : `${Math.round(p * 100)}%`,
}));

import CategoryBrowser from "@/components/CategoryBrowser";
import SearchBar from "@/components/SearchBar";
import { TeamSeasonJourney } from "@/components/TeamSeasonJourney";
import { EvolutionViewWithFallback } from "@/components/golf/GolfWinnerEvolutionChart";
import SettledPathChart from "@/components/event/SettledPathChart";
import { TwoSidedHistoryTimeline } from "@/components/event/TwoSidedTimeline";
import WinnerEvolutionChart from "@/components/event/WinnerEvolutionChart";

type MinimalNode = {
  tagName?: string;
  childNodes?: MinimalNode[];
  textContent: string;
  [extra: string]: unknown;
};

function walkNodes(root: MinimalNode): MinimalNode[] {
  const out: MinimalNode[] = [root];
  for (const child of root.childNodes ?? []) {
    out.push(...walkNodes(child));
  }
  return out;
}

function getReactProps(node: MinimalNode): Record<string, unknown> {
  const key = Object.keys(node).find((k) => k.startsWith("__reactProps$"));
  return key ? ((node[key] as Record<string, unknown>) ?? {}) : {};
}

function findByTag(root: MinimalNode, tag: string): MinimalNode[] {
  const upper = tag.toUpperCase();
  return walkNodes(root).filter((n) => n.tagName?.toUpperCase() === upper);
}

function findButton(root: MinimalNode, label: string | RegExp): MinimalNode {
  const btn = findByTag(root, "button").find((b) => {
    const text = (b.textContent ?? "").trim();
    const aria = String(b["aria-label"] ?? "");
    return typeof label === "string"
      ? text === label || aria === label
      : label.test(text) || label.test(aria);
  });
  if (!btn) {
    throw new Error(`Button matching ${String(label)} not found in:\n${root.textContent}`);
  }
  return btn;
}

async function clickButton(root: MinimalNode, label: string | RegExp) {
  const btn = findButton(root, label);
  const props = getReactProps(btn);
  const onClick = props.onClick as (() => void) | undefined;
  if (!onClick) throw new Error(`No React onClick handler on ${String(label)}`);
  await act(async () => {
    onClick();
  });
}

async function flush() {
  for (let i = 0; i < 6; i++) {
    await act(async () => {
      await new Promise((r) => setTimeout(r, 15));
    });
  }
}

function mount(ui: React.ReactElement): { host: MinimalNode; unmount: () => Promise<void> } {
  const host = document.createElement("div") as unknown as MinimalNode;
  const root: Root = createRoot(host as unknown as Element);
  act(() => {
    root.render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
        {ui}
      </SWRConfig>
    );
  });
  return {
    host,
    unmount: async () => {
      await act(async () => {
        root.unmount();
      });
    },
  };
}

const twoPointHistory = {
  outcomes: [
    {
      outcome_id: 1,
      name: "Outcome A",
      probability: 0.45,
      history: [
        { timestamp: "2026-10-01T00:00:00Z", probability: 0.4 },
        { timestamp: "2026-10-02T00:00:00Z", probability: 0.45 },
      ],
    },
  ],
};

describe("#14655 approved failed-read UI rows (error != empty)", () => {
  beforeEach(() => {
    jest.resetAllMocks();
    mockFetchTrendingSearches.mockResolvedValue({ trending: [] });
  });

  it("CategoryBrowser: rejected categories read shows retry, not null", async () => {
    mockFetchFuturesCategories
      .mockRejectedValueOnce(new Error("503"))
      .mockResolvedValueOnce({
        total: 12,
        categories: [{ key: "politics", count: 12 }],
      });

    const { host, unmount } = mount(<CategoryBrowser />);
    await flush();
    expect(host.textContent).toContain("Couldn't load categories.");

    await clickButton(host, "Try again");
    await flush();
    expect(host.textContent).toContain("Browse by category");
    await unmount();
  });

  it("CategoryBrowser: rejected browse keeps 'No markets found' for empty 200 only", async () => {
    mockFetchFuturesCategories.mockResolvedValue({
      total: 1,
      categories: [{ key: "politics", count: 1 }],
    });
    mockFetchFuturesBrowse
      .mockRejectedValueOnce(new Error("503"))
      .mockResolvedValueOnce({ items: [], total: 0, has_more: false });

    const { host, unmount } = mount(<CategoryBrowser />);
    await flush();

    await clickButton(host, /Browse Politics markets/i);
    await flush();

    expect(host.textContent).toContain("Couldn't load these markets.");
    expect(host.textContent).not.toContain("No markets found");

    await clickButton(host, "Try again");
    await flush();
    expect(host.textContent).toContain("No markets found");
    await unmount();
  });

  it("SearchBar: keeps dropdown open with retry when typeahead rejects", async () => {
    jest.useFakeTimers();
    try {
      mockFetchTypeahead
        .mockRejectedValueOnce(new Error("503"))
        .mockResolvedValueOnce({
          suggestions: [
            {
              type: "team",
              text: "Boston Celtics",
              href: "/sport/basketball/nba/team/boston-celtics",
            },
          ],
          collections: [],
        });

      const { host, unmount } = mount(<SearchBar />);
      const input = findByTag(host, "input")[0];
      const onChange = getReactProps(input).onChange as
        | ((e: { target: { value: string } }) => void)
        | undefined;
      expect(onChange).toBeDefined();

      await act(async () => {
        onChange!({ target: { value: "celtics" } });
      });

      await act(async () => {
        jest.advanceTimersByTime(200);
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(host.textContent).toContain("Couldn't load suggestions.");

      await clickButton(host, "Try again");
      await act(async () => {
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(host.textContent).toContain("Boston Celtics");
      await unmount();
    } finally {
      jest.useRealTimers();
    }
  });

  it("TeamSeasonJourney: shows heading + retry on rejection, hides on sparse 200", async () => {
    mockFetchFuturesHistory
      .mockRejectedValueOnce(new Error("503"))
      .mockResolvedValueOnce({
        outcomes: [{ outcome_id: 1, name: "NBA Champion", history: [] }],
      });

    const { host, unmount } = mount(
      <TeamSeasonJourney
        futures={[
          {
            market_id: 42,
            outcome_id: 1,
            market_name: "NBA Champion",
            outcome_name: "Celtics",
            probability: 0.25,
            is_championship: true,
          } as never,
        ]}
        teamColor="#008348"
        season="2026-27"
      />
    );
    await flush();

    expect(host.textContent).toContain("Season Journey");
    expect(host.textContent).toContain("Couldn't load.");

    await clickButton(host, "Try again");
    await flush();
    expect(host.textContent).toBe("");
    await unmount();
  });

  it("GolfWinnerEvolutionChart: surfaces error instead of falling through on rejection", async () => {
    mockFetchFuturesHistory
      .mockRejectedValueOnce(new Error("503"))
      .mockResolvedValueOnce({
        outcomes: [
          ...twoPointHistory.outcomes,
          { ...twoPointHistory.outcomes[0], outcome_id: 2, name: "Outcome B" },
        ],
      });

    const { host, unmount } = mount(
      <EvolutionViewWithFallback
        marketIds={[101, 102]}
        marketNames={["Masters Winner", "Top 10"]}
        marketName="Masters — Win Probability"
        defaultTopN={5}
        hours={168}
      />
    );
    await flush();

    expect(host.textContent).toContain("Couldn't load.");
    expect(host.textContent).toContain("Masters — Win Probability");

    await clickButton(host, "Try again");
    await flush();
    const ev = walkNodes(host).find((n) => n["data-testid"] === "mock-evolution-view");
    expect(ev?.textContent).toBe("Masters — Win Probability");
    await unmount();
  });

  it("Event charts (Settled, TwoSided, WinnerEvolution): failed shows retry while empty hides and withheld stays distinct", async () => {
    mockFetchFuturesHistory
      .mockRejectedValueOnce(new Error("503"))
      .mockResolvedValueOnce(twoPointHistory);

    const settled = mount(<SettledPathChart marketId={501} />);
    await flush();
    expect(settled.host.textContent).toContain("Path to resolution");
    expect(settled.host.textContent).toContain("Couldn't load.");
    await clickButton(settled.host, "Try again");
    await flush();
    expect(
      walkNodes(settled.host).some((n) => n["data-testid"] === "mock-futures-chart")
    ).toBe(true);
    await settled.unmount();

    mockFetchFuturesHistory
      .mockRejectedValueOnce(new Error("503"))
      .mockResolvedValueOnce({
        outcomes: [],
        history_range: { requested: "full", served_history: "partial" },
      });
    const twoSided = mount(<TwoSidedHistoryTimeline marketId={502} defaultHours={8760} />);
    await flush();
    expect(twoSided.host.textContent).toContain("Probability timeline");
    await clickButton(twoSided.host, "Try again");
    await flush();
    const tsChart = walkNodes(twoSided.host).find(
      (n) => n["data-testid"] === "mock-futures-chart"
    );
    expect(tsChart?.["data-withheld"]).toBe("true");
    await twoSided.unmount();

    mockFetchFuturesHistory
      .mockRejectedValueOnce(new Error("503"))
      .mockResolvedValueOnce({ outcomes: [] });
    const winner = mount(<WinnerEvolutionChart marketId={503} />);
    await flush();
    expect(winner.host.textContent).toContain("Winner evolution");
    await clickButton(winner.host, "Try again");
    await flush();
    expect(winner.host.textContent).toBe("");
    await winner.unmount();
  });
});
