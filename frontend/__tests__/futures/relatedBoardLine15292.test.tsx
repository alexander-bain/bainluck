/**
 * #15292 — a next-team board's page links the second board for the same player.
 *
 * Search shows one row per player when two venues each list such a board, so
 * without this line the other board is hidden. The real market page is mounted,
 * in both directions: the line is there when the reply names a board, and the
 * page has no trace of it when the reply names none.
 */
import "../helpers/minimalDom";
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { SWRConfig } from "swr";

jest.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(""),
  useRouter: () => ({ replace: () => {}, push: () => {} }),
}));
jest.mock("@/hooks", () => ({
  usePageTracking: () => {},
  useScrollDepth: () => {},
  useEngagementTime: () => {},
  usePinnedFutures: () => ({ isPinned: () => false, togglePin: () => {}, isMaxReached: false }),
}));
jest.mock("@/components/Analytics", () => ({ useAnalyticsContext: () => ({ track: () => {} }) }));
jest.mock("@/hooks/useMarketStream", () => ({ useMarketStream: () => {} }));
jest.mock("@/hooks/useFuturesDetailStream", () => ({ useFuturesDetailStream: () => {} }));
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ children, href, ...rest }: { children: React.ReactNode; href: unknown }) =>
    React.createElement("a", { href: String(href), ...rest }, children),
}));
jest.mock("@/components/FuturesChart", () => ({ __esModule: true, FuturesChart: () => null }));

let relatedBoard: { id: number; closes: string | null } | undefined;

jest.mock("@/lib/api", () => ({
  ...jest.requireActual("@/lib/api"),
  fetchFuturesMarket: jest.fn(async () => ({
    id: 888001,
    name: "Jo Fairwater's Next Team",
    status: "open",
    market_type: "field",
    mutually_exclusive: true,
    source: "kalshi",
    created_at: "2020-01-01T00:00:00Z",
    updated_at: "2020-02-14T12:00:00Z",
    outcomes: ["Harbor Lanterns", "Ridge Foxes", "Birch Lake Magpies"].map((name, i) => ({
      id: i + 1,
      name,
      probability: [0.5, 0.3, 0.2][i],
      rank: i + 1,
      rank_change_24h: null,
      is_winner: false,
      last_updated: "2020-02-14T12:00:00Z",
    })),
    ...(relatedBoard ? { related_board: relatedBoard } : {}),
  })),
  fetchFuturesHistory: jest.fn(async () => ({ market_id: 888001, hours: 720, outcomes: [] })),
  fetchRelatedEvents: jest.fn(async () => ({ events: [] })),
}));

import FuturesDetailPage from "../../app/futures/[id]/page";

type El = HTMLElement & { [k: string]: unknown };
const descendants = (node: El): El[] => [
  node,
  ...Array.from(node.childNodes).flatMap((n) => descendants(n as El)),
];

/** Mounts the page and returns every "Related" line on it, and the page's text. */
async function open(board: typeof relatedBoard) {
  relatedBoard = board;
  const host = document.createElement("div") as unknown as El;
  const root = createRoot(host as unknown as Element);
  await act(async () => {
    root.render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
        <FuturesDetailPage params={{ id: "888001" }} />
      </SWRConfig>,
    );
    await new Promise<void>((r) => setTimeout(r, 25));
  });
  const nodes = descendants(host);
  const lines = nodes
    .filter((n) => n["data-testid"] === "related-board-link")
    .map((n) => ({ text: n.textContent, href: n["href"] }));
  const text = host.textContent ?? "";
  await act(async () => root.unmount());
  return { lines, text };
}

describe("#15292 — the second board for the same player", () => {
  it("one line links to it and says when it closes: no number, no venue name", async () => {
    const { lines, text } = await open({ id: 888002, closes: "2020-07-31T16:00:00+00:00" });
    expect(text).toContain("Harbor Lanterns");
    expect(lines).toEqual([
      {
        text: "Related: a second board for this player, closing Jul 31, 2020.",
        href: "/futures/888002",
      },
    ]);
    expect(lines[0].text).not.toMatch(/%|kalshi|polymarket/i);
  });

  it("a board with no closing date is still linked, and no date is made up", async () => {
    const { lines } = await open({ id: 888002, closes: null });
    expect(lines.map((l) => l.text)).toEqual(["Related: a second board for this player."]);
  });

  it("no second board: the page is as it was", async () => {
    const { lines, text } = await open(undefined);
    expect(text).toContain("Harbor Lanterns");
    expect(lines).toEqual([]);
    expect(text).not.toContain("Related:");
  });
});
