/**
 * Market page (/futures/[id]) — failed vs truly empty states.
 *
 * - 500 market failure shows retryable error ("Tap to retry") without claiming "Market not found";
 *   404 shows "Market not found" with no retry button.
 * - Non-504 history error (500/429/network) and malformed 200 history payload render
 *   FailedReadNotice ("Couldn't load probability history." + "Try again") inside
 *   [data-testid="futures-history-error"] instead of claiming "Limited probability history available".
 * - Clicking "Try again" retries fetchFuturesHistory and renders the chart/empty state when resolved.
 * - Preserves #14002 standing ruling 5 (initial 504 timeout omits the chart/error block)
 *   and preserves FuturesTrendEmptyState when outcomes: [] genuinely arrives.
 */
import "../helpers/minimalDom";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";

jest.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(""),
  useRouter: () => ({ replace: () => {}, push: () => {} }),
}));
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ children, href, ...rest }: { children: React.ReactNode; href: unknown }) =>
    React.createElement("a", { href: String(href), ...rest }, children),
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
jest.mock("@/components/FuturesChart", () => ({
  __esModule: true,
  FuturesChart: ({ historyData }: { historyData: { name: string }[] }) =>
    React.createElement("div", { "data-testid": "futures-chart" }, historyData.map((h) => h.name).join(",")),
}));

jest.mock("@/lib/api", () => ({
  ...jest.requireActual("@/lib/api"),
  fetchFuturesMarket: jest.fn(),
  fetchFuturesHistory: jest.fn(),
  fetchRelatedEvents: jest.fn(async () => ({ events: [] })),
  fetchProgression: jest.fn(async () => ({ stages: [] })),
  fetchFuturesGroup: jest.fn(async () => ({ markets: [], threshold_groups: {} })),
  fetchEventConcept: jest.fn(async () => ({ children: [] })),
}));

import FuturesDetailPage from "@/app/futures/[id]/page";
import { fetchFuturesMarket, fetchFuturesHistory } from "@/lib/api";

interface FakeEl {
  nodeType?: number;
  tagName?: string;
  childNodes?: FakeEl[];
  textContent?: string;
  [extra: string]: unknown;
}

function findAll(root: FakeEl | null | undefined, pred: (el: FakeEl) => boolean, out: FakeEl[] = []): FakeEl[] {
  if (!root) return out;
  if (root.nodeType === 1 && pred(root)) out.push(root);
  for (const ch of root.childNodes ?? []) findAll(ch, pred, out);
  return out;
}

const until = async (pred: () => boolean, what: string) => {
  const deadline = Date.now() + 2500;
  while (!pred()) {
    if (Date.now() > deadline) throw new Error(`timed out waiting for: ${what}`);
    await act(async () => {
      await new Promise((r) => setTimeout(r, 10));
    });
  }
};

async function clickButton(btn: FakeEl | undefined) {
  await act(async () => {
    if (!btn) return;
    const propsKey = Object.keys(btn).find((k) => k.startsWith("__reactProps$"));
    const props = propsKey ? (btn[propsKey] as { onClick?: (e?: unknown) => void }) : undefined;
    if (typeof props?.onClick === "function") props.onClick({ preventDefault() {}, stopPropagation() {} });
  });
}

const MARKET = {
  id: 9911,
  name: "Harbor Cup Winner",
  status: "open",
  mutually_exclusive: true,
  source: "kalshi",
  created_at: "2025-10-01T00:00:00+00:00",
  updated_at: "2025-11-15T00:00:00+00:00",
  outcomes: [
    { id: 1, name: "Maya United", probability: 0.54, rank: 1, is_winner: false, last_updated: "2025-11-15T00:00:00+00:00" },
    { id: 2, name: "Devon Athletic", probability: 0.31, rank: 2, is_winner: false, last_updated: "2025-11-15T00:00:00+00:00" },
  ],
};

describe("Market page (/futures/[id]) — failed vs truly empty states", () => {
  const mockMarket = fetchFuturesMarket as jest.Mock;
  const mockHistory = fetchFuturesHistory as jest.Mock;

  beforeEach(() => {
    jest.clearAllMocks();
    (window as unknown as Record<string, unknown>).history = { state: null, replaceState: jest.fn() };
    (document.body as unknown as FakeEl).childNodes = [];
  });

  it("market 500 error renders retryable failure without claiming 'Market not found', whereas 404 says 'Market not found'", async () => {
    mockMarket.mockRejectedValueOnce(Object.assign(new Error("Internal server error"), { status: 500 }));
    const host = document.createElement("div");
    const root: Root = createRoot(host);
    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <FuturesDetailPage params={{ id: "9911" }} />
        </SWRConfig>,
      );
    });
    await until(() => (host.textContent ?? "").includes("Couldn't load this market"), "market 500 error");

    const h = host as unknown as FakeEl;
    expect(h.textContent).not.toContain("Market not found");

    mockMarket.mockRejectedValueOnce(Object.assign(new Error("Not found"), { status: 404 }));
    const retry = findAll(h, (el) => el.tagName === "BUTTON")[0];
    expect(retry).toBeDefined();
    await clickButton(retry);
    await until(() => (host.textContent ?? "").includes("Market not found"), "market 404");

    expect(h.textContent).toContain("Market not found");
    expect(findAll(h, (el) => el.tagName === "BUTTON")).toHaveLength(0);

    await act(async () => root.unmount());
  });

  it("non-504 history failure renders FailedReadNotice with retry instead of 'Limited probability history available', and recovers cleanly", async () => {
    mockMarket.mockResolvedValue(MARKET);
    mockHistory
      .mockRejectedValueOnce(Object.assign(new Error("HTTP 500"), { status: 500 }))
      .mockResolvedValueOnce({
        market_id: 9911,
        market_name: "Harbor Cup Winner",
        hours: 168,
        actual_hours: 168,
        sparse: false,
        total_data_points: 0,
        outcomes: [],
      });

    const host = document.createElement("div");
    const root: Root = createRoot(host);
    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <FuturesDetailPage params={{ id: "9911" }} />
        </SWRConfig>,
      );
    });
    await until(
      () => findAll(host as unknown as FakeEl, (el) => el["data-testid"] === "futures-history-error").length > 0,
      "history 500 error",
    );

    const h = host as unknown as FakeEl;
    const errBox = findAll(h, (el) => el["data-testid"] === "futures-history-error")[0];
    expect(errBox).toBeDefined();
    expect(findAll(errBox, (el) => el["role"] === "alert").length).toBeGreaterThanOrEqual(1);
    expect(h.textContent).toContain("Couldn't load probability history.");
    expect(h.textContent).not.toContain("Limited probability history available");

    const retry = findAll(errBox, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))[0];
    expect(retry).toBeDefined();
    await clickButton(retry);
    await until(
      () => (host.textContent ?? "").includes("No readings in"),
      "history empty recovery",
    );

    expect(findAll(h, (el) => el["data-testid"] === "futures-history-error")).toHaveLength(0);
    expect(findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))).toHaveLength(0);
    expect(h.textContent).toContain("No readings in");

    await act(async () => root.unmount());
  });

  it("malformed HTTP 200 history payload missing outcomes array renders FailedReadNotice rather than empty state", async () => {
    mockMarket.mockResolvedValue(MARKET);
    mockHistory.mockResolvedValueOnce({ ok: true });

    const host = document.createElement("div");
    const root: Root = createRoot(host);
    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <FuturesDetailPage params={{ id: "9911" }} />
        </SWRConfig>,
      );
    });
    await until(
      () => findAll(host as unknown as FakeEl, (el) => el["data-testid"] === "futures-history-error").length > 0,
      "malformed history",
    );

    const h = host as unknown as FakeEl;
    expect(findAll(h, (el) => el["data-testid"] === "futures-history-error")).toHaveLength(1);
    expect(h.textContent).toContain("Couldn't load probability history.");
    expect(h.textContent).not.toContain("Limited probability history available");

    await act(async () => root.unmount());
  });

  it("null HTTP 200 history payload renders FailedReadNotice instead of empty 'No readings in' state", async () => {
    mockMarket.mockResolvedValue(MARKET);
    mockHistory.mockResolvedValueOnce(null);

    const host = document.createElement("div");
    const root: Root = createRoot(host);
    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <FuturesDetailPage params={{ id: "9911" }} />
        </SWRConfig>,
      );
    });
    await until(
      () => findAll(host as unknown as FakeEl, (el) => el["data-testid"] === "futures-history-error").length > 0,
      "null history payload",
    );

    const h = host as unknown as FakeEl;
    expect(findAll(h, (el) => el["data-testid"] === "futures-history-error")).toHaveLength(1);
    expect(h.textContent).toContain("Couldn't load probability history.");
    expect(h.textContent).not.toContain("No readings in");

    await act(async () => root.unmount());
  });

  it("outcomes array containing a null entry renders FailedReadNotice without crashing the market page", async () => {
    mockMarket.mockResolvedValue(MARKET);
    mockHistory.mockResolvedValueOnce({
      market_id: 9911,
      market_name: "Harbor Cup Winner",
      hours: 168,
      actual_hours: 168,
      sparse: false,
      total_data_points: 1,
      outcomes: [
        { outcome_id: 1, name: "Maya United", history: [{ timestamp: "2025-11-15T00:00:00+00:00", probability: 0.54 }] },
        null,
      ],
    });

    const host = document.createElement("div");
    const root: Root = createRoot(host);
    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <FuturesDetailPage params={{ id: "9911" }} />
        </SWRConfig>,
      );
    });
    await until(
      () => findAll(host as unknown as FakeEl, (el) => el["data-testid"] === "futures-history-error").length > 0,
      "null outcome entry in history payload",
    );

    const h = host as unknown as FakeEl;
    expect(h.textContent).toContain("Harbor Cup Winner");
    expect(findAll(h, (el) => el["data-testid"] === "futures-history-error")).toHaveLength(1);
    expect(h.textContent).toContain("Couldn't load probability history.");
    expect(h.textContent).not.toContain("No readings in");

    await act(async () => root.unmount());
  });
});
