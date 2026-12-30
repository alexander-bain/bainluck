/** @jest-environment jsdom */
/**
 * #11527 — A STALLED EXAMPLES LOAD SAYS SO IN SECONDS, NOT AFTER A MINUTE.
 *
 * On the Accuracy page a reader taps a curve point and a box opens under the
 * chart: "Sample outcomes — Kalshi, 70-80% bucket · Loading examples…". The
 * route behind it was fixed (#14317, #14431, #14836) and answers in a fraction
 * of a second. What was left is the request that never answers at all:
 * `fetchCalibrationExamples` ran on `apiFetch`'s defaults — 20 s an attempt,
 * two retries, 1 s and 2 s between them — so the box said "Loading examples…"
 * for 63 s before its error line appeared.
 *
 * What is pinned here, on the real page, the real chart and the real
 * `apiFetch`, with only the network and the clock replaced:
 *
 *   1. the stalled read becomes the panel's own error line between 10 and 15
 *      seconds after the tap, on ONE request, with nothing queued behind it —
 *      and the reader's next tap asks again, because that tap is the retry;
 *   2. the error never reads as an empty bucket — and an empty bucket never
 *      reads as an error (both directions, so neither sentence can be the
 *      catch-all);
 *   3. only this read is shortened: `fetchCalibration`, on the shared defaults,
 *      still waits its 20 s and still asks three times;
 *   4. the error line is a plain block of text, so at phone width it wraps
 *      inside the box instead of running out of it.
 *   5. a stalled tap answers only for itself: it never writes over the point
 *      tapped next, and never opens a box the reader has closed.
 *
 * FAKE TIMERS ONLY. Nothing below waits on the wall clock or reads today's
 * date: the clock is created at a fixed instant and moved by hand.
 *
 * jsdom has no layout engine, so (4) cannot measure 390 px. It reads the class
 * contract instead — the property combinations that stop a line wrapping — as
 * `futuresCardFitsAt390_4244_4245` and `calibrationTablesFitAt375_8581` do.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import CalibrationPage from "@/app/calibration/page";
import {
  CALIBRATION_EXAMPLES_MAX_RETRIES,
  CALIBRATION_EXAMPLES_TIMEOUT_MS,
  fetchCalibration,
  fetchCalibrationExamples,
  setAuthTokenGetter,
  type CalibrationData,
} from "@/lib/api";

// The page reads its curve through SWR. Handing the hook a payload is what the
// other calibration page suites do; the examples read does NOT go through SWR,
// so it still runs the real `fetchCalibrationExamples` and the real `apiFetch`.
jest.mock("swr", () => ({
  __esModule: true,
  default: () => ({ data: (global as unknown as { __calPayload: unknown }).__calPayload }),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: () => {},
  useScrollDepth: () => {},
  useEngagementTime: () => {},
}));

jest.mock("next/link", () => {
  const ReactLib = require("react");
  return {
    __esModule: true,
    default: ({ href, children, ...props }: { href: string; children: React.ReactNode }) =>
      ReactLib.createElement("a", { href, ...props }, children),
  };
});

/** The three sentences the panel can show instead of rows. */
const LOADING = "Loading examples";
const FAILED = "Couldn’t load examples. Try again.";
const EMPTY = "No individual examples available for this source/bucket.";

/** What `apiFetch` throws for any read it timed out (`lib/api.ts`). */
const TIMED_OUT = "The request timed out. Wait a moment and try again.";

/** The agreed window for a stalled read to become the error line. */
const EARLIEST_MS = 10_000;
const LATEST_MS = 15_000;

/** A fixed "now" just after the payload below was generated. */
const NOW = new Date("2020-06-01T12:05:00Z");

function bucket(source: string, idx: number) {
  const avg = 0.05 + idx * 0.1;
  return {
    bucket_idx: idx,
    source,
    category: "baseball",
    price_moved: true,
    n: 4_000,
    winners: Math.round(4_000 * avg),
    avg_prob: avg,
    sum_prob: 4_000 * avg,
    sum_sq_err: 400,
    ci_lower: Math.max(0, avg - 0.02),
    ci_upper: Math.min(1, avg + 0.02),
  };
}

function makePayload(): CalibrationData {
  const sources = ["kalshi", "polymarket"];
  const tenths = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9];
  return {
    buckets: sources.flatMap((s) => tenths.map((i) => bucket(s, i))),
    total_markets: 20_000,
    total_outcomes: 80_000,
    total_winners: 40_000,
    mce_ci_lower: 0.01,
    mce_ci_upper: 0.05,
    mce_closing_line: 0.03,
    mce_opening_price: 0.04,
    generated_at: "2020-06-01T12:00:00Z",
    date_range: { start: "2020-01-01", end: "2020-06-01" },
    by_source: sources.map((source) => ({ source, ece: 0.02, mce: 0.05, n: 40_000 })),
    by_category: [{ category: "baseball", ece: 0.02, n: 80_000 }],
    corrections: [],
  } as unknown as CalibrationData;
}

/**
 * A request that never answers. It ends only when its caller aborts it, the
 * way a real `fetch` does: by rejecting with an `AbortError`.
 */
function stalledFetch(): jest.Mock {
  return jest.fn(
    (_url: unknown, init?: RequestInit) =>
      new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener(
          "abort",
          () => reject(new DOMException("The operation was aborted.", "AbortError")),
          { once: true },
        );
      }),
  );
}

function answered(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: () => null },
    json: async () => body,
  } as unknown as Response;
}

let host: HTMLDivElement;
let root: Root;
const originalFetch = global.fetch;

beforeEach(() => {
  (globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  jest.useFakeTimers({ now: NOW });
  setAuthTokenGetter(null);
  (global as unknown as { __calPayload: CalibrationData }).__calPayload = makePayload();
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  jest.useRealTimers();
  global.fetch = originalFetch;
});

async function advance(ms: number) {
  await act(async () => {
    await jest.advanceTimersByTimeAsync(ms);
  });
}

/** Tap one point on one source's own curve, the way a reader does. */
async function tapPoint(provider: string, bucketLabel: string) {
  const card = host.querySelector(
    `[data-testid="calibration-provider-panel"][data-provider="${provider}"]`,
  );
  if (!card) throw new Error(`no By Source panel for ${provider}`);
  const point = Array.from(card.querySelectorAll("g")).find(
    (g) =>
      g.style.cursor === "pointer" &&
      (g.querySelector("title")?.textContent ?? "").startsWith(`${bucketLabel}:`),
  );
  if (!point) throw new Error(`no tappable ${bucketLabel} point on ${provider}`);
  await act(async () => {
    point.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  });
  // Let the tap's own promises settle: with no sign-in token to wait for,
  // `apiFetch` has placed its request by the time this returns.
  await advance(0);
}

/** The examples box, found by the one control only it has. */
function panel(): HTMLElement {
  const close = host.querySelector('button[aria-label="Close examples"]');
  const box = close?.parentElement?.parentElement;
  if (!box) throw new Error("the examples box is not on the page");
  return box as HTMLElement;
}

const panelText = () => panel().textContent ?? "";

function examplesRequests(fetchMock: jest.Mock): string[] {
  return fetchMock.mock.calls
    .map((c) => String(c[0]))
    .filter((u) => u.includes("/api/calibration/examples"));
}

describe("#11527 — a stalled examples load on the Accuracy page", () => {
  it("becomes the error line between 10 and 15 seconds, on one request", async () => {
    const fetchMock = stalledFetch();
    global.fetch = fetchMock as unknown as typeof fetch;
    act(() => root.render(<CalibrationPage />));

    await tapPoint("kalshi", "70-80%");
    expect(panelText()).toContain("Sample outcomes — Kalshi, 70-80% bucket");
    expect(panelText()).toContain(LOADING);
    // The request the issue timed on production, to the letter.
    expect(examplesRequests(fetchMock)).toEqual([
      expect.stringContaining("/api/calibration/examples?source=kalshi&bucket=7&well_traded=1"),
    ]);

    // Not too early: a slow answer still gets a fair wait.
    await advance(EARLIEST_MS - 1);
    expect(panelText()).toContain(LOADING);
    expect(panelText()).not.toContain(FAILED);

    // Not too late: by 15 s the reader has been told.
    await advance(LATEST_MS - (EARLIEST_MS - 1));
    expect(panelText()).toContain(FAILED);
    expect(panelText()).not.toContain(LOADING);
    expect(examplesRequests(fetchMock)).toHaveLength(1);

    // And it stays told. Before the fix two more requests were queued behind
    // the first, and the box was still "Loading" 60 s in.
    await advance(120_000);
    expect(examplesRequests(fetchMock)).toHaveLength(1);
    expect(panelText()).toContain(FAILED);
  });

  it("never shows the stalled load as an empty bucket", async () => {
    global.fetch = stalledFetch() as unknown as typeof fetch;
    act(() => root.render(<CalibrationPage />));

    await tapPoint("kalshi", "70-80%");
    await advance(LATEST_MS);

    expect(panelText()).toContain(FAILED);
    expect(panelText()).not.toContain(EMPTY);
    expect(panel().querySelector('[data-testid="calibration-examples-list"]')).toBeNull();
    expect(panel().querySelector("table")).toBeNull();
  });

  it("still tells the reader by 15 seconds when the sign-in token is slow too", async () => {
    // `apiFetch` asks for the sign-in token before it places the request and
    // waits up to 2.5 s for it. The reader's wait is the two together.
    setAuthTokenGetter(() => new Promise<string | null>(() => {}));
    const fetchMock = stalledFetch();
    global.fetch = fetchMock as unknown as typeof fetch;
    act(() => root.render(<CalibrationPage />));

    await tapPoint("kalshi", "70-80%");
    expect(panelText()).toContain(LOADING);

    await advance(LATEST_MS);
    expect(panelText()).toContain(FAILED);
    expect(examplesRequests(fetchMock)).toHaveLength(1);
  });

  it("asks again when the reader taps again, and shows what comes back", async () => {
    // No hidden retry is only fair if "Try again" works: the next tap is a new
    // request, and nothing about the failed one is left on the box.
    const fetchMock = stalledFetch();
    global.fetch = fetchMock as unknown as typeof fetch;
    act(() => root.render(<CalibrationPage />));

    await tapPoint("kalshi", "70-80%");
    await advance(LATEST_MS);
    expect(panelText()).toContain(FAILED);

    fetchMock.mockImplementation(async () =>
      answered(200, {
        source: "kalshi",
        bucket_idx: 7,
        examples: [{
          market_name: "Harbor City vs Pine Ridge",
          outcome_name: "Harbor City",
          price: 0.74,
          result: "Yes",
          settle_date: "2020-05-30T00:00:00Z",
        }],
        note: null,
      }),
    );
    await tapPoint("kalshi", "70-80%");

    expect(examplesRequests(fetchMock)).toHaveLength(2);
    expect(panelText()).toContain("Harbor City vs Pine Ridge");
    expect(panelText()).not.toContain(FAILED);
    expect(panelText()).not.toContain(LOADING);
  });

  it("keeps the point tapped next on screen when the stalled one gives up", async () => {
    // The first tap stalls; the reader taps another point, which answers.
    let calls = 0;
    const stalled = stalledFetch();
    global.fetch = jest.fn((url: unknown, init?: RequestInit) =>
      ++calls === 1
        ? stalled(url, init)
        : Promise.resolve(answered(200, {
            source: "kalshi",
            bucket_idx: 3,
            examples: [{
              market_name: "Harbor City vs Pine Ridge",
              outcome_name: "Harbor City",
              price: 0.34,
              result: "No",
              settle_date: "2020-05-30T00:00:00Z",
            }],
            note: null,
          })),
    ) as unknown as typeof fetch;
    act(() => root.render(<CalibrationPage />));

    await tapPoint("kalshi", "70-80%");
    expect(panelText()).toContain(LOADING);
    await tapPoint("kalshi", "30-40%");
    expect(panelText()).toContain("Kalshi, 30-40% bucket");
    expect(panelText()).toContain("Harbor City vs Pine Ridge");

    await advance(LATEST_MS);
    expect(panelText()).toContain("Kalshi, 30-40% bucket");
    expect(panelText()).toContain("Harbor City vs Pine Ridge");
    expect(panelText()).not.toContain(FAILED);
  });

  it("does not open a closed box again when the stalled load gives up", async () => {
    global.fetch = stalledFetch() as unknown as typeof fetch;
    act(() => root.render(<CalibrationPage />));

    await tapPoint("kalshi", "70-80%");
    const close = panel().querySelector<HTMLButtonElement>('button[aria-label="Close examples"]')!;
    act(() => close.click());
    expect(host.querySelector('button[aria-label="Close examples"]')).toBeNull();

    await advance(LATEST_MS);
    expect(host.querySelector('button[aria-label="Close examples"]')).toBeNull();
    expect(host.textContent).not.toContain(FAILED);
  });

  it("shows the server's own 503 as the same error line, at once", async () => {
    // What the route sends when it spends its budget (`routes/calibration.py`).
    const fetchMock = jest.fn(async () =>
      answered(503, { source: "kalshi", bucket_idx: 7, reason: "examples_query_timeout" }),
    );
    global.fetch = fetchMock as unknown as typeof fetch;
    act(() => root.render(<CalibrationPage />));

    await tapPoint("kalshi", "70-80%");

    expect(panelText()).toContain(FAILED);
    expect(panelText()).not.toContain(EMPTY);
    expect(examplesRequests(fetchMock)).toHaveLength(1);
  });

  it("CONTROL: a bucket the server says is empty reads as empty, not as a failure", async () => {
    global.fetch = jest.fn(async () =>
      answered(200, { source: "kalshi", bucket_idx: 7, examples: [], note: null }),
    ) as unknown as typeof fetch;
    act(() => root.render(<CalibrationPage />));

    await tapPoint("kalshi", "70-80%");

    expect(panelText()).toContain(EMPTY);
    expect(panelText()).not.toContain(FAILED);
    expect(panelText()).not.toContain(LOADING);
  });

  it("CONTROL: an answer that arrives inside the wait is shown, and no error follows it", async () => {
    let answer: (r: Response) => void = () => {};
    global.fetch = jest.fn(
      () => new Promise<Response>((resolve) => { answer = resolve; }),
    ) as unknown as typeof fetch;
    act(() => root.render(<CalibrationPage />));

    await tapPoint("kalshi", "70-80%");
    await advance(EARLIEST_MS - 1);
    expect(panelText()).toContain(LOADING);

    await act(async () => {
      answer(answered(200, {
        source: "kalshi",
        bucket_idx: 7,
        examples: [{
          market_name: "Harbor City vs Pine Ridge",
          outcome_name: "Harbor City",
          price: 0.74,
          result: "Yes",
          settle_date: "2020-05-30T00:00:00Z",
        }],
        note: null,
      }));
    });
    await advance(0);
    expect(panelText()).toContain("Harbor City vs Pine Ridge");
    expect(panelText()).toContain("74.0%");

    await advance(120_000);
    expect(panelText()).toContain("Harbor City vs Pine Ridge");
    expect(panelText()).not.toContain(FAILED);
  });

  it("keeps the error line a plain block of text, so it wraps at phone width", async () => {
    global.fetch = stalledFetch() as unknown as typeof fetch;
    act(() => root.render(<CalibrationPage />));
    await tapPoint("kalshi", "70-80%");
    await advance(LATEST_MS);

    const line = Array.from(panel().querySelectorAll("div")).find(
      (el) => el.children.length === 0 && el.textContent === FAILED,
    );
    expect(line).toBeDefined();

    // Whole class names, never substrings: `sm:whitespace-nowrap` and
    // `whitespace-nowrap` say opposite things about a phone.
    const stopsWrapping = (cls: string) =>
      /^(whitespace-(nowrap|pre)|truncate|shrink-0|flex-shrink-0|flex-none|w-max|min-w-max|w-screen)$/.test(cls) ||
      /^(w|min-w)-\[/.test(cls);
    // From the sentence up to the box that holds it. `white-space` is
    // inherited, so a no-wrap on the box would reach the line too.
    for (let el: HTMLElement | null = line!; el; el = el === panel() ? null : el.parentElement) {
      expect(Array.from(el.classList).filter(stopsWrapping)).toEqual([]);
    }
    // The line is the box's own child, not an item squeezed into a flex row.
    expect(line!.parentElement).toBe(panel());
    expect(Array.from(panel().classList)).not.toContain("flex");
  });
});

describe("#11527 — the shorter wait belongs to this one read", () => {
  it("names a budget inside the agreed window and no hidden retries", () => {
    expect(CALIBRATION_EXAMPLES_TIMEOUT_MS).toBeGreaterThanOrEqual(EARLIEST_MS);
    expect(CALIBRATION_EXAMPLES_TIMEOUT_MS).toBeLessThanOrEqual(LATEST_MS);
    expect(CALIBRATION_EXAMPLES_MAX_RETRIES).toBe(0);
  });

  it("times the examples read out once, with the sentence every timed-out read uses", async () => {
    const fetchMock = stalledFetch();
    global.fetch = fetchMock as unknown as typeof fetch;

    // A flag, not an awaited promise: on the old defaults this read is still
    // pending at 15 s, and the suite must go red on the assertion below rather
    // than sit on a promise only the real clock could end.
    let outcome: string | null = null;
    void fetchCalibrationExamples("polymarket", 3, false).then(
      () => { outcome = "answered"; },
      (e: Error) => { outcome = e.message; },
    );
    await jest.advanceTimersByTimeAsync(LATEST_MS);

    expect(outcome).toBe(TIMED_OUT);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(String(fetchMock.mock.calls[0][0])).toContain(
      "/api/calibration/examples?source=polymarket&bucket=3&well_traded=0",
    );
  });

  it("CONTROL: the page's main read keeps the shared 20 s and its two retries", async () => {
    const fetchMock = stalledFetch();
    global.fetch = fetchMock as unknown as typeof fetch;

    let outcome: string | null = null;
    void fetchCalibration().then(
      () => { outcome = "answered"; },
      (e: Error) => { outcome = e.message; },
    );

    // Where the examples read has already given up, this one is still on its
    // first attempt.
    await jest.advanceTimersByTimeAsync(LATEST_MS);
    expect(outcome).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(1);

    // 20 s, then 1 s, then the second attempt; 20 s, then 2 s, then the third.
    await jest.advanceTimersByTimeAsync(21_000 - LATEST_MS);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    await jest.advanceTimersByTimeAsync(22_000);
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(outcome).toBeNull();

    await jest.advanceTimersByTimeAsync(20_000);
    expect(outcome).toBe(TIMED_OUT);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });
});
