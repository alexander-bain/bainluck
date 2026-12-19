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
import { assignSeriesColors, conventionalSeriesColor } from "@/lib/seriesColors";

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

  it("history 404 and 410 distinguish missing/removed history with role=status and no retry", async () => {
    mockMarket.mockResolvedValue(MARKET);
    mockHistory.mockRejectedValueOnce(Object.assign(new Error("Not found"), { status: 404 }));

    const host404 = document.createElement("div");
    const root404: Root = createRoot(host404);
    await act(async () => {
      root404.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <FuturesDetailPage params={{ id: "9911" }} />
        </SWRConfig>,
      );
    });
    await until(
      () => findAll(host404 as unknown as FakeEl, (el) => el["data-testid"] === "futures-history-error").length > 0,
      "history 404 error",
    );
    const err404 = findAll(host404 as unknown as FakeEl, (el) => el["data-testid"] === "futures-history-error")[0];
    expect(findAll(err404, (el) => el["role"] === "status").length).toBeGreaterThanOrEqual(1);
    expect(err404.textContent).toContain("Probability history not found");
    expect(findAll(err404, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))).toHaveLength(0);
    await act(async () => root404.unmount());

    mockHistory.mockRejectedValueOnce(Object.assign(new Error("Gone"), { status: 410 }));
    const host410 = document.createElement("div");
    const root410: Root = createRoot(host410);
    await act(async () => {
      root410.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <FuturesDetailPage params={{ id: "9911" }} />
        </SWRConfig>,
      );
    });
    await until(
      () => findAll(host410 as unknown as FakeEl, (el) => el["data-testid"] === "futures-history-error").length > 0,
      "history 410 error",
    );
    const err410 = findAll(host410 as unknown as FakeEl, (el) => el["data-testid"] === "futures-history-error")[0];
    expect(findAll(err410, (el) => el["role"] === "status").length).toBeGreaterThanOrEqual(1);
    expect(err410.textContent).toContain("This probability history is no longer listed");
    expect(findAll(err410, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))).toHaveLength(0);
    await act(async () => root410.unmount());
  });

  it("populated chart keeps plotted lines when a refresh returns HTTP 200 null or [null] outcome, and Retry recovers", async () => {
    const validHistory = {
      market_id: 9911,
      market_name: "Harbor Cup Winner",
      hours: 168,
      actual_hours: 168,
      sparse: false,
      total_data_points: 2,
      outcomes: [
        { outcome_id: 1, name: "Maya United", history: [{ timestamp: "2025-11-15T00:00:00+00:00", probability: 0.54 }] },
        { outcome_id: 2, name: "Devon Athletic", history: [{ timestamp: "2025-11-15T00:00:00+00:00", probability: 0.31 }] },
      ],
    };
    const badOutcomeHistory = {
      ...validHistory,
      outcomes: [validHistory.outcomes[0], null],
    };
    mockMarket.mockResolvedValue(MARKET);
    mockHistory
      .mockResolvedValueOnce(validHistory)
      .mockResolvedValueOnce(null)
      .mockResolvedValueOnce(badOutcomeHistory)
      .mockResolvedValueOnce(validHistory);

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
      () => findAll(host as unknown as FakeEl, (el) => el["data-testid"] === "futures-chart").length > 0,
      "initial populated futures chart",
    );
    const h = host as unknown as FakeEl;
    expect(findAll(h, (el) => el["data-testid"] === "futures-chart")[0].textContent).toBe("Maya United,Devon Athletic");

    // Trigger a refresh via range chip tap -> returns HTTP 200 null
    const nextRangeBtn = findAll(
      h,
      (el) => el.tagName === "BUTTON" && el["aria-pressed"] === "false" && /^(1D|1W|1M|All)$/.test((el.textContent ?? "").trim()),
    )[0];
    expect(nextRangeBtn).toBeDefined();
    await clickButton(nextRangeBtn);
    await until(() => mockHistory.mock.calls.length >= 2, "refresh call returning null");
    await until(
      () => findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again")).length > 0,
      "retry control after null refresh",
    );
    expect(findAll(h, (el) => el["data-testid"] === "futures-chart")[0].textContent).toBe("Maya United,Devon Athletic");

    // Retry -> returns HTTP 200 with [valid, null] outcome -> chart STILL stays
    const retry1 = findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))[0];
    await clickButton(retry1);
    await until(() => mockHistory.mock.calls.length >= 3, "retry call returning null outcome");
    await until(
      () => findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again")).length > 0,
      "retry control after null outcome refresh",
    );
    expect(findAll(h, (el) => el["data-testid"] === "futures-chart")[0].textContent).toBe("Maya United,Devon Athletic");

    // Retry -> valid reply clears error & preserves chart
    const retry2 = findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))[0];
    await clickButton(retry2);
    await until(() => mockHistory.mock.calls.length >= 4, "recovery call");
    await until(
      () => findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again")).length === 0,
      "retry button clears on recovery",
    );
    expect(findAll(h, (el) => el["data-testid"] === "futures-chart")[0].textContent).toBe("Maya United,Devon Athletic");

    await act(async () => root.unmount());
  });

  it("populated chart keeps both plotted lines when a refresh returns empty point objects or points without timestamp", async () => {
    const validHistory = {
      market_id: 9911,
      market_name: "Harbor Cup Winner",
      hours: 168,
      actual_hours: 168,
      sparse: false,
      total_data_points: 12,
      outcomes: [
        {
          outcome_id: 1,
          name: "Maya United",
          history: Array.from({ length: 6 }, (_, i) => ({
            timestamp: `2025-11-15T0${i}:00:00+00:00`,
            probability: 0.54,
          })),
        },
        {
          outcome_id: 2,
          name: "Devon Athletic",
          history: Array.from({ length: 6 }, (_, i) => ({
            timestamp: `2025-11-15T0${i}:00:00+00:00`,
            probability: 0.31,
          })),
        },
      ],
    };
    const emptyPointObjects = {
      ...validHistory,
      outcomes: [
        { outcome_id: 1, name: "Maya United", history: Array.from({ length: 6 }, () => ({})) },
        { outcome_id: 2, name: "Devon Athletic", history: Array.from({ length: 6 }, () => ({})) },
      ],
    };
    const probOnlyPoints = {
      ...validHistory,
      outcomes: [
        { outcome_id: 1, name: "Maya United", history: Array.from({ length: 6 }, () => ({ probability: 0.54 })) },
        { outcome_id: 2, name: "Devon Athletic", history: Array.from({ length: 6 }, () => ({ probability: 0.31 })) },
      ],
    };
    mockMarket.mockResolvedValue(MARKET);
    mockHistory
      .mockResolvedValueOnce(validHistory)
      .mockResolvedValueOnce(emptyPointObjects)
      .mockResolvedValueOnce(probOnlyPoints)
      .mockResolvedValueOnce(validHistory);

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
      () => findAll(host as unknown as FakeEl, (el) => el["data-testid"] === "futures-chart").length > 0,
      "initial 6-point chart",
    );
    const h = host as unknown as FakeEl;
    expect(findAll(h, (el) => el["data-testid"] === "futures-chart")[0].textContent).toBe("Maya United,Devon Athletic");

    const rangeBtn = findAll(
      h,
      (el) => el.tagName === "BUTTON" && el["aria-pressed"] === "false" && /^(1D|1W|1M|All)$/.test((el.textContent ?? "").trim()),
    )[0];
    await clickButton(rangeBtn);
    await until(() => mockHistory.mock.calls.length >= 2, "refresh with empty objects");
    await until(
      () => findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again")).length > 0,
      "retry shown after empty point objects",
    );
    expect(findAll(h, (el) => el["data-testid"] === "futures-chart")[0].textContent).toBe("Maya United,Devon Athletic");
    expect(h.textContent).not.toContain("Limited probability history available");

    const retry1 = findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))[0];
    await clickButton(retry1);
    await until(() => mockHistory.mock.calls.length >= 3, "retry with prob-only objects");
    await until(
      () => findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again")).length > 0,
      "retry shown after timestamp-less objects",
    );
    expect(findAll(h, (el) => el["data-testid"] === "futures-chart")[0].textContent).toBe("Maya United,Devon Athletic");
    expect(h.textContent).not.toContain("Limited probability history available");

    const retry2 = findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))[0];
    await clickButton(retry2);
    await until(() => mockHistory.mock.calls.length >= 4, "valid recovery");
    await until(
      () => findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again")).length === 0,
      "retry cleared after valid recovery",
    );
    expect(findAll(h, (el) => el["data-testid"] === "futures-chart")[0].textContent).toBe("Maya United,Devon Athletic");

    await act(async () => root.unmount());
  });

  it("populated chart rejects outcomes missing outcome_id and probabilities outside [0, 1] (1.3 and -0.3)", async () => {
    const validHistory = {
      market_id: 9911,
      market_name: "Harbor Cup Winner",
      hours: 168,
      actual_hours: 168,
      sparse: false,
      total_data_points: 12,
      outcomes: [
        {
          outcome_id: 1,
          name: "Maya United",
          history: Array.from({ length: 6 }, (_, i) => ({
            timestamp: `2025-11-15T0${i}:00:00+00:00`,
            probability: 0.54,
          })),
        },
        {
          outcome_id: 2,
          name: "Devon Athletic",
          history: Array.from({ length: 6 }, (_, i) => ({
            timestamp: `2025-11-15T0${i}:00:00+00:00`,
            probability: 0.31,
          })),
        },
      ],
    };
    const missingOutcomeId = {
      ...validHistory,
      outcomes: [
        { name: "Maya United", history: validHistory.outcomes[0].history },
        { name: "Devon Athletic", history: validHistory.outcomes[1].history },
      ],
    };
    const outOfRangeProb = {
      ...validHistory,
      outcomes: [
        {
          outcome_id: 1,
          name: "Maya United",
          history: Array.from({ length: 6 }, (_, i) => ({
            timestamp: `2025-11-15T0${i}:00:00+00:00`,
            probability: 1.3,
          })),
        },
        {
          outcome_id: 2,
          name: "Devon Athletic",
          history: Array.from({ length: 6 }, (_, i) => ({
            timestamp: `2025-11-15T0${i}:00:00+00:00`,
            probability: -0.3,
          })),
        },
      ],
    };
    mockMarket.mockResolvedValue(MARKET);
    mockHistory
      .mockResolvedValueOnce(validHistory)
      .mockResolvedValueOnce(missingOutcomeId)
      .mockResolvedValueOnce(outOfRangeProb)
      .mockResolvedValueOnce(validHistory);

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
      () => findAll(host as unknown as FakeEl, (el) => el["data-testid"] === "futures-chart").length > 0,
      "initial populated futures chart",
    );
    const h = host as unknown as FakeEl;

    const rangeBtn = findAll(
      h,
      (el) => el.tagName === "BUTTON" && el["aria-pressed"] === "false" && /^(1D|1W|1M|All)$/.test((el.textContent ?? "").trim()),
    )[0];
    await clickButton(rangeBtn);
    await until(() => mockHistory.mock.calls.length >= 2, "refresh missing outcome_id");
    await until(
      () => findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again")).length > 0,
      "retry shown after missing outcome_id",
    );
    expect(findAll(h, (el) => el["data-testid"] === "futures-chart")[0].textContent).toBe("Maya United,Devon Athletic");

    const retry1 = findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))[0];
    await clickButton(retry1);
    await until(() => mockHistory.mock.calls.length >= 3, "retry out-of-range probs");
    await until(
      () => findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again")).length > 0,
      "retry shown after out-of-range probs",
    );
    expect(findAll(h, (el) => el["data-testid"] === "futures-chart")[0].textContent).toBe("Maya United,Devon Athletic");

    const retry2 = findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))[0];
    await clickButton(retry2);
    await until(() => mockHistory.mock.calls.length >= 4, "valid recovery");
    await until(
      () => findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again")).length === 0,
      "retry cleared",
    );
    expect(findAll(h, (el) => el["data-testid"] === "futures-chart")[0].textContent).toBe("Maya United,Devon Athletic");

    await act(async () => root.unmount());
  });

  it("populated chart rejects fractional outcome_ids (+0.5) and duplicate outcome_ids", async () => {
    const validHistory = {
      market_id: 9911,
      market_name: "Harbor Cup Winner",
      hours: 168,
      actual_hours: 168,
      sparse: false,
      total_data_points: 12,
      outcomes: [
        {
          outcome_id: 1,
          name: "Maya United",
          history: Array.from({ length: 6 }, (_, i) => ({
            timestamp: `2025-11-15T0${i}:00:00+00:00`,
            probability: 0.54,
          })),
        },
        {
          outcome_id: 2,
          name: "Devon Athletic",
          history: Array.from({ length: 6 }, (_, i) => ({
            timestamp: `2025-11-15T0${i}:00:00+00:00`,
            probability: 0.31,
          })),
        },
      ],
    };
    const fractionalIds = {
      ...validHistory,
      outcomes: [
        { ...validHistory.outcomes[0], outcome_id: 1.5 },
        { ...validHistory.outcomes[1], outcome_id: 2.5 },
      ],
    };
    const duplicateIds = {
      ...validHistory,
      outcomes: [
        { ...validHistory.outcomes[0], outcome_id: 1, name: "Maya United" },
        { ...validHistory.outcomes[1], outcome_id: 1, name: "Devon Athletic" },
      ],
    };

    mockMarket.mockResolvedValue(MARKET);
    mockHistory
      .mockResolvedValueOnce(validHistory)
      .mockResolvedValueOnce(fractionalIds)
      .mockResolvedValueOnce(duplicateIds)
      .mockResolvedValueOnce(validHistory);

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
      () => findAll(host as unknown as FakeEl, (el) => el["data-testid"] === "futures-chart").length > 0,
      "initial chart before fractional/duplicate outcome_id",
    );
    const h = host as unknown as FakeEl;

    const rangeBtn = findAll(
      h,
      (el) => el.tagName === "BUTTON" && el["aria-pressed"] === "false" && /^(1D|1W|1M|All)$/.test((el.textContent ?? "").trim()),
    )[0];
    await clickButton(rangeBtn);
    await until(() => mockHistory.mock.calls.length >= 2, "refresh with fractional outcome_ids");
    await until(
      () => findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again")).length > 0,
      "retry shown after fractional outcome_ids",
    );
    expect(findAll(h, (el) => el["data-testid"] === "futures-chart")[0].textContent).toBe("Maya United,Devon Athletic");

    const retry1 = findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))[0];
    await clickButton(retry1);
    await until(() => mockHistory.mock.calls.length >= 3, "retry with duplicate outcome_ids");
    await until(
      () => findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again")).length > 0,
      "retry shown after duplicate outcome_ids",
    );
    expect(findAll(h, (el) => el["data-testid"] === "futures-chart")[0].textContent).toBe("Maya United,Devon Athletic");

    const retry2 = findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))[0];
    await clickButton(retry2);
    await until(() => mockHistory.mock.calls.length >= 4, "recovery with valid integer distinct outcome_ids");
    await until(
      () => findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again")).length === 0,
      "retry cleared after valid outcome_ids",
    );
    expect(findAll(h, (el) => el["data-testid"] === "futures-chart")[0].textContent).toBe("Maya United,Devon Athletic");

    await act(async () => root.unmount());
  });

  it("rejects history outcomes with missing, null, or object names without blanking the page or replacing good history", async () => {
    // Direct colour-picker guard: non-string labels never throw.
    expect(conventionalSeriesColor(null)).toBeNull();
    expect(conventionalSeriesColor({})).toBeNull();
    expect(assignSeriesColors([null, {}, "Maya United"], ["#111111", "#222222", "#333333"])).toEqual([
      "#111111",
      "#222222",
      "#333333",
    ]);

    const validHistory = {
      market_id: 9911,
      market_name: "Harbor Cup Winner",
      hours: 168,
      actual_hours: 168,
      sparse: false,
      total_data_points: 12,
      outcomes: [
        {
          outcome_id: 1,
          name: "Maya United",
          history: Array.from({ length: 6 }, (_, i) => ({
            timestamp: `2025-11-15T0${i}:00:00+00:00`,
            probability: 0.54,
          })),
        },
        {
          outcome_id: 2,
          name: "Devon Athletic",
          history: Array.from({ length: 6 }, (_, i) => ({
            timestamp: `2025-11-15T0${i}:00:00+00:00`,
            probability: 0.31,
          })),
        },
      ],
    };
    const missingName = {
      ...validHistory,
      outcomes: [
        validHistory.outcomes[0],
        { outcome_id: 2, history: validHistory.outcomes[1].history },
      ],
    };
    const nullName = {
      ...validHistory,
      outcomes: [
        validHistory.outcomes[0],
        { ...validHistory.outcomes[1], name: null },
      ],
    };
    const objectName = {
      ...validHistory,
      outcomes: [
        validHistory.outcomes[0],
        { ...validHistory.outcomes[1], name: {} },
      ],
    };

    mockMarket.mockResolvedValue(MARKET);
    mockHistory
      .mockResolvedValueOnce(validHistory)
      .mockResolvedValueOnce(missingName)
      .mockResolvedValueOnce(nullName)
      .mockResolvedValueOnce(objectName)
      .mockResolvedValueOnce(validHistory);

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
      () => findAll(host as unknown as FakeEl, (el) => el["data-testid"] === "futures-chart").length > 0,
      "initial chart before unusable outcome names",
    );
    const h = host as unknown as FakeEl;

    const rangeBtn = findAll(
      h,
      (el) => el.tagName === "BUTTON" && el["aria-pressed"] === "false" && /^(1D|1W|1M|All)$/.test((el.textContent ?? "").trim()),
    )[0];
    await clickButton(rangeBtn);
    await until(() => mockHistory.mock.calls.length >= 2, "refresh missing outcome name");
    await until(
      () => findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again")).length > 0,
      "retry shown after missing outcome name",
    );
    expect(findAll(h, (el) => el["data-testid"] === "futures-chart")[0].textContent).toBe("Maya United,Devon Athletic");

    for (const [step, label] of [
      [3, "null outcome name"],
      [4, "object outcome name"],
    ] as const) {
      const retry = findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))[0];
      await clickButton(retry);
      await until(() => mockHistory.mock.calls.length >= step, label);
      await until(
        () => findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again")).length > 0,
        `retry shown after ${label}`,
      );
      expect(findAll(h, (el) => el["data-testid"] === "futures-chart")[0].textContent).toBe("Maya United,Devon Athletic");
    }

    const recoveryRetry = findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))[0];
    await clickButton(recoveryRetry);
    await until(() => mockHistory.mock.calls.length >= 5, "recovery after valid names");
    await until(
      () => findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again")).length === 0,
      "retry cleared after valid names",
    );
    expect(findAll(h, (el) => el["data-testid"] === "futures-chart")[0].textContent).toBe("Maya United,Devon Athletic");
    await act(async () => root.unmount());

    for (const badInit of [missingName, nullName, objectName]) {
      mockHistory.mockResolvedValueOnce(badInit);
      const errHost = document.createElement("div");
      const errRoot: Root = createRoot(errHost);
      await act(async () => {
        errRoot.render(
          <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
            <FuturesDetailPage params={{ id: "9911" }} />
          </SWRConfig>,
        );
      });
      await until(
        () => findAll(errHost as unknown as FakeEl, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again")).length > 0,
        "initial unusable outcome name shows Retry instead of blanking",
      );
      await act(async () => errRoot.unmount());
    }
  });
});
