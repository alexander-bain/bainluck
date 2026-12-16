/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";

jest.mock("@/hooks", () => ({
  usePageTracking: () => {},
  useScrollDepth: () => {},
  useEngagementTime: () => {},
}));

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ children, href, ...rest }: { children: React.ReactNode; href: unknown }) =>
    React.createElement("a", { href: String(href), ...rest }, children),
}));

jest.mock("@/lib/api", () => ({
  ...jest.requireActual("@/lib/api"),
  fetchCalibration: jest.fn(),
  fetchEvalsSearch: jest.fn(),
  fetchEvalsGroupings: jest.fn(),
}));

import EvalsPage from "@/app/evals/page";
import { fetchCalibration, fetchEvalsGroupings, fetchEvalsSearch } from "@/lib/api";
import { calibrationFixture } from "@/lib/evals/fixtures/calibration";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const fetchCalibrationMock = fetchCalibration as jest.Mock;
const fetchEvalsSearchMock = fetchEvalsSearch as jest.Mock;
const fetchEvalsGroupingsMock = fetchEvalsGroupings as jest.Mock;

async function flushMicrotasks(): Promise<void> {
  await act(async () => {
    for (let i = 0; i < 6; i += 1) {
      await Promise.resolve();
    }
  });
}

describe("/evals live-read retry vs empty state (#15847)", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    jest.clearAllMocks();
    host = document.createElement("div");
    document.body.appendChild(host);
  });

  afterEach(async () => {
    if (root) {
      await act(async () => root?.unmount());
      root = null;
    }
    host.remove();
  });

  async function mountPage(): Promise<HTMLDivElement> {
    root = createRoot(host);
    await act(async () => {
      root?.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
          <EvalsPage />
        </SWRConfig>,
      );
    });
    await flushMicrotasks();
    return host;
  }

  it("shows Try again buttons on failed live reads and recovers into ready metrics on click", async () => {
    fetchCalibrationMock
      .mockRejectedValueOnce(new Error("500 calibration"))
      .mockResolvedValue(calibrationFixture({ availability: "fresh" }));
    fetchEvalsSearchMock
      .mockRejectedValueOnce(new Error("500 search"))
      .mockResolvedValue({
        as_of: "2024-11-15T12:00:00Z",
        practice: {
          searches: 120,
          graded: 120,
          excluded: 0,
          total_weight: 200,
          right_first: 80,
          wrong_first: 20,
          unclear: 10,
          nothing_shown: 10,
        },
        held_back: {
          searches: 30,
          graded: 30,
          total_weight: 30,
          right_first: 20,
          wrong_first: 5,
          unclear: 3,
          nothing_shown: 2,
        },
      });
    fetchEvalsGroupingsMock
      .mockRejectedValueOnce(new Error("500 groupings"))
      .mockResolvedValue({
        as_of: "2024-11-15T12:00:00Z",
        total: 40,
        keep: 36,
        kill: 4,
        keep_rate: 0.9,
      });

    await mountPage();

    const forwardRetry = host.querySelector('[data-testid="evals-forward-retry"]') as HTMLButtonElement | null;
    const topTruthRetry = host.querySelector('[data-testid="evals-top-truth-retry"]') as HTMLButtonElement | null;
    const searchRetry = host.querySelector('[data-testid="evals-search-retry"]') as HTMLButtonElement | null;
    const groupingsRetry = host.querySelector('[data-testid="evals-groupings-retry"]') as HTMLButtonElement | null;

    expect(host.querySelector('[data-testid="evals-forward-unavailable"]')?.textContent).toBe("Unavailable right now.");
    expect(forwardRetry).not.toBeNull();
    expect(topTruthRetry).not.toBeNull();
    expect(searchRetry).not.toBeNull();
    expect(groupingsRetry).not.toBeNull();

    await act(async () => {
      topTruthRetry?.click();
      searchRetry?.click();
      groupingsRetry?.click();
    });
    await flushMicrotasks();

    expect(host.querySelector('[data-testid="evals-forward-proof"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="evals-search-retry"]')).toBeNull();
    expect(host.querySelector('[data-testid="evals-groupings-retry"]')).toBeNull();
    expect(host.querySelector('[data-testid="evals-ladder-cell-search-humanGrades"]')?.textContent).toContain("Right result first");
    expect(host.querySelector('[data-evals-needs-list]')?.textContent).toContain("36 kept of 40");
  });

  it("omits Retry buttons when payloads return 200 without dated live totals", async () => {
    fetchCalibrationMock.mockResolvedValue(calibrationFixture({ generated_at: undefined }));
    fetchEvalsSearchMock.mockResolvedValue({
      as_of: null,
      practice: { searches: 0, graded: 0, excluded: 0, total_weight: 0, right_first: 0, wrong_first: 0, unclear: 0, nothing_shown: 0 },
      held_back: { searches: 0, graded: 0, total_weight: 0, right_first: 0, wrong_first: 0, unclear: 0, nothing_shown: 0 },
    });
    fetchEvalsGroupingsMock.mockResolvedValue({
      as_of: null,
      total: 0,
      keep: 0,
      kill: 0,
      keep_rate: 0,
    });

    await mountPage();

    expect(host.querySelector('[data-testid="evals-forward-unavailable"]')?.textContent).toBe("Unavailable right now.");
    expect(host.querySelector('[data-testid="evals-forward-retry"]')).toBeNull();
    expect(host.querySelector('[data-testid="evals-top-truth-retry"]')).toBeNull();
    expect(host.querySelector('[data-testid="evals-search-retry"]')).toBeNull();
    expect(host.querySelector('[data-testid="evals-groupings-retry"]')).toBeNull();
  });

  it("ignores rapid double-taps while a retry request is already in flight and renders 44px Groupings retry", async () => {
    let resolveCal!: (val: unknown) => void;
    let resolveSearch!: (val: unknown) => void;
    let resolveGroupings!: (val: unknown) => void;

    fetchCalibrationMock
      .mockRejectedValueOnce(new Error("500 calibration"))
      .mockImplementation(() => new Promise((r) => { resolveCal = r; }));
    fetchEvalsSearchMock
      .mockRejectedValueOnce(new Error("500 search"))
      .mockImplementation(() => new Promise((r) => { resolveSearch = r; }));
    fetchEvalsGroupingsMock
      .mockRejectedValueOnce(new Error("500 groupings"))
      .mockImplementation(() => new Promise((r) => { resolveGroupings = r; }));

    await mountPage();

    const topTruthRetry = host.querySelector('[data-testid="evals-top-truth-retry"]') as HTMLButtonElement | null;
    const searchRetry = host.querySelector('[data-testid="evals-search-retry"]') as HTMLButtonElement | null;
    const groupingsRetry = host.querySelector('[data-testid="evals-groupings-retry"]') as HTMLButtonElement | null;

    expect(groupingsRetry?.className).toContain("min-h-[44px]");

    await act(async () => {
      topTruthRetry?.click();
      topTruthRetry?.click();
      searchRetry?.click();
      searchRetry?.click();
      groupingsRetry?.click();
      groupingsRetry?.click();
    });

    expect(fetchCalibrationMock).toHaveBeenCalledTimes(2);
    expect(fetchEvalsSearchMock).toHaveBeenCalledTimes(2);
    expect(fetchEvalsGroupingsMock).toHaveBeenCalledTimes(2);

    resolveCal(calibrationFixture({ availability: "fresh" }));
    resolveSearch({
      as_of: "2024-11-15T12:00:00Z",
      practice: { searches: 120, graded: 120, excluded: 0, total_weight: 200, right_first: 80, wrong_first: 20, unclear: 10, nothing_shown: 10 },
      held_back: { searches: 30, graded: 30, total_weight: 30, right_first: 20, wrong_first: 5, unclear: 3, nothing_shown: 2 },
    });
    resolveGroupings({ as_of: "2024-11-15T12:00:00Z", total: 40, keep: 36, kill: 4, keep_rate: 0.9 });
    await flushMicrotasks();
  });

  it("preserves previously loaded values when a late refresh or background error arrives", async () => {
    const validCal = calibrationFixture({ availability: "fresh" });
    const validSearch = {
      as_of: "2024-11-15T12:00:00Z",
      practice: { searches: 120, graded: 120, excluded: 0, total_weight: 200, right_first: 80, wrong_first: 20, unclear: 10, nothing_shown: 10 },
      held_back: { searches: 30, graded: 30, total_weight: 30, right_first: 20, wrong_first: 5, unclear: 3, nothing_shown: 2 },
    };
    const validGroupings = { as_of: "2024-11-15T12:00:00Z", total: 40, keep: 36, kill: 4, keep_rate: 0.9 };

    fetchCalibrationMock.mockResolvedValueOnce(validCal).mockRejectedValueOnce(new Error("500 late cal"));
    fetchEvalsSearchMock.mockResolvedValueOnce(validSearch).mockRejectedValueOnce(new Error("500 late search"));
    fetchEvalsGroupingsMock.mockResolvedValueOnce(validGroupings).mockRejectedValueOnce(new Error("500 late groupings"));

    await mountPage();

    expect(host.querySelector('[data-testid="evals-forward-proof"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="evals-ladder-cell-search-humanGrades"]')?.textContent).toContain("Right result first");
    expect(host.querySelector('[data-evals-needs-list]')?.textContent).toContain("36 kept of 40");
  });
});
