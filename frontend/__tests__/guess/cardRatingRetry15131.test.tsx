/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

const mockCaptureMessage = jest.fn();
jest.mock("@sentry/nextjs", () => ({
  captureMessage: (...args: unknown[]) => mockCaptureMessage(...args),
}));

import CardRatingBar from "@/app/guess/CardRatingBar";
import { loadCardDownReason, loadCardVote } from "@/lib/guess/api";
import {
  clearFailedCardRating,
  enqueueFailedCardRating,
  flushPendingCardRatings,
  getUnsavedCardRatingDropCount,
  MAX_RATING_RETRY_ATTEMPTS,
} from "@/lib/guess/ratingRetry";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushUi() {
  for (let i = 0; i < 6; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

describe("#15131 failed card rating does not show Thanks and retries boundedly", () => {
  const origFetch = globalThis.fetch;
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    window.localStorage.clear();
    mockCaptureMessage.mockReset();
    host = document.createElement("div");
    document.body.appendChild(host);
  });

  afterEach(() => {
    if (root) {
      act(() => {
        root?.unmount();
      });
      root = null;
    }
    host.remove();
    globalThis.fetch = origFetch;
  });

  it("accepts only one reason while the first choice is being sent", async () => {
    const day = "2025-11-15";
    const reasons: string[] = [];
    let finish!: () => void;
    const held = new Promise<void>((resolve) => {
      finish = resolve;
    });
    globalThis.fetch = jest.fn(async (_url, init) => {
      const body = JSON.parse(String(init?.body));
      if (body.reason) {
        reasons.push(body.reason);
        await held;
      }
      return { ok: true, status: 200 } as Response;
    }) as typeof fetch;
    root = createRoot(host);
    await act(async () => {
      root!.render(<CardRatingBar day={day} cardId="card-one" />);
    });
    const tap = (id: string) => host.querySelector<HTMLButtonElement>(`[data-testid="${id}"]`)?.click();
    await act(async () => tap("rate-card-down"));
    await act(async () => tap("rate-card-down-reason-confusing"));
    await act(async () => tap("rate-card-down-reason-too_hard"));
    finish();
    await flushUi();
    expect(reasons).toEqual(["confusing"]);
    expect(loadCardDownReason(day, "card-one")).toBe("confusing");
  });

  it("preserves a later card and down reason while a retry is in flight", async () => {
    const day = "2025-11-15";
    const sent: Array<{ card_id: string; reason?: string }> = [];
    let release!: () => void;
    const pending = new Promise<void>((resolve) => {
      release = resolve;
    });
    globalThis.fetch = jest.fn(async (_url, init) => {
      sent.push(JSON.parse(String(init?.body)));
      if (sent.length === 1) await pending;
      return { ok: true, status: 200, json: async () => ({ status: "ok" }) } as Response;
    }) as typeof fetch;
    enqueueFailedCardRating({ day, cardId: "one", target: "card", vote: "down" });
    const first = flushPendingCardRatings(day);
    enqueueFailedCardRating({ day, cardId: "one", target: "card", vote: "down", reason: "confusing" });
    enqueueFailedCardRating({ day, cardId: "two", target: "card", vote: "up" });
    release();
    await first;
    await flushPendingCardRatings(day);
    expect(sent.map((row) => [row.card_id, row.reason])).toEqual([
      ["one", undefined],
      ["one", "confusing"],
      ["two", undefined],
    ]);
  });

  it("does not show Thanks or save locally when reason POST fails, and shows no error", async () => {
    const day = "2025-11-15";
    let calls = 0;
    globalThis.fetch = jest.fn(async () => {
      calls += 1;
      if (calls === 1) {
        return { ok: true, status: 200, json: async () => ({ status: "ok" }) } as Response;
      }
      return { ok: false, status: 500, json: async () => ({ detail: "boom" }) } as Response;
    }) as typeof fetch;

    root = createRoot(host);
    await act(async () => {
      root!.render(<CardRatingBar day={day} cardId="f-1" />);
    });
    await flushUi();

    await act(async () => {
      (host.querySelector('[data-testid="rate-card-down"]') as HTMLButtonElement).click();
    });
    await flushUi();

    await act(async () => {
      (host.querySelector('[data-testid="rate-card-down-reason-confusing"]') as HTMLButtonElement).click();
    });
    await flushUi();

    expect(calls).toBe(2);
    expect(loadCardDownReason(day, "f-1")).toBeNull();
    expect(host.querySelector('[data-testid="card-down-thanks"]')).toBeNull();
    expect(host.textContent).not.toContain("Thanks.");
    expect(host.textContent?.toLowerCase()).not.toContain("error");
    expect(host.textContent?.toLowerCase()).not.toContain("could not save");
  });

  it("retries failed card rating on the next card/visit that day and never double-sends once saved", async () => {
    const day = "2025-11-15";
    const sentPayloads: Array<Record<string, unknown>> = [];
    let shouldFail = true;

    globalThis.fetch = jest.fn(async (_url: string | URL | Request, init?: RequestInit) => {
      const body = init?.body ? JSON.parse(String(init.body)) : {};
      sentPayloads.push(body);
      if (shouldFail) {
        return { ok: false, status: 503, json: async () => ({ detail: "unavailable" }) } as Response;
      }
      return { ok: true, status: 200, json: async () => ({ status: "ok" }) } as Response;
    }) as typeof fetch;

    root = createRoot(host);
    await act(async () => {
      root!.render(<CardRatingBar day={day} cardId="f-2" />);
    });
    await flushUi();

    await act(async () => {
      (host.querySelector('[data-testid="rate-card-up"]') as HTMLButtonElement).click();
    });
    await flushUi();

    expect(sentPayloads).toHaveLength(1);
    expect(loadCardVote(day, "f-2", "card")).toBeNull();

    shouldFail = false;
    await act(async () => {
      root!.render(<CardRatingBar day={day} cardId="f-3" />);
    });
    await flushUi();

    expect(sentPayloads).toHaveLength(2);
    expect(sentPayloads[1]).toEqual({ day, card_id: "f-2", target: "card", vote: "up" });
    expect(loadCardVote(day, "f-2", "card")).toBe("up");

    await act(async () => {
      root!.render(<CardRatingBar day={day} cardId="f-4" />);
    });
    await flushUi();

    expect(sentPayloads).toHaveLength(2);
  });

  it("stops retrying after MAX_RATING_RETRY_ATTEMPTS failures, logs dropped count, and reports to Sentry once per day", async () => {
    const day = "2025-11-15";
    const warnSpy = jest.spyOn(console, "warn").mockImplementation(() => {});
    const prevDsn = process.env.NEXT_PUBLIC_SENTRY_DSN;
    process.env.NEXT_PUBLIC_SENTRY_DSN = "https://examplePublicKey@o0.ingest.sentry.io/0";
    let postCount = 0;

    globalThis.fetch = jest.fn(async () => {
      postCount += 1;
      return { ok: false, status: 500, json: async () => ({ detail: "down" }) } as Response;
    }) as typeof fetch;

    try {
      enqueueFailedCardRating({ day, cardId: "f-drop", target: "card", vote: "down", reason: "too_hard" });
      for (let i = 0; i < MAX_RATING_RETRY_ATTEMPTS + 2; i += 1) {
        await flushPendingCardRatings(day);
      }
      await flushUi();

      expect(postCount).toBe(MAX_RATING_RETRY_ATTEMPTS);
      expect(getUnsavedCardRatingDropCount(day)).toBe(1);
      expect(warnSpy).toHaveBeenCalledTimes(1);
      expect(String(warnSpy.mock.calls[0]?.[0] ?? "")).toContain("dropped=1");
      expect(mockCaptureMessage).toHaveBeenCalledTimes(1);
      expect(mockCaptureMessage).toHaveBeenCalledWith(
        "[guess] card rating never saved (dropped=1, day=2025-11-15)",
        expect.objectContaining({ level: "warning", extra: { dropped: 1, day: "2025-11-15" } }),
      );

      // A second dropped rating on the same browser & day increments the local drop log, but does not re-report to Sentry.
      enqueueFailedCardRating({ day, cardId: "f-drop-2", target: "card", vote: "up" });
      for (let i = 0; i < MAX_RATING_RETRY_ATTEMPTS; i += 1) {
        await flushPendingCardRatings(day);
      }
      await flushUi();

      expect(getUnsavedCardRatingDropCount(day)).toBe(2);
      expect(warnSpy).toHaveBeenCalledTimes(2);
      expect(mockCaptureMessage).toHaveBeenCalledTimes(1);
    } finally {
      warnSpy.mockRestore();
      if (prevDsn === undefined) {
        delete process.env.NEXT_PUBLIC_SENTRY_DSN;
      } else {
        process.env.NEXT_PUBLIC_SENTRY_DSN = prevDsn;
      }
    }
  });

  it("prunes stale failed ratings from earlier days and clears skipped items cleanly", async () => {
    const warnSpy = jest.spyOn(console, "warn").mockImplementation(() => {});
    let postCount = 0;
    globalThis.fetch = jest.fn(async () => {
      postCount += 1;
      return { ok: true, status: 200, json: async () => ({ status: "ok" }) } as Response;
    }) as typeof fetch;

    try {
      enqueueFailedCardRating({ day: "2025-11-14", cardId: "old-1", target: "card", vote: "up" });
      await flushPendingCardRatings("2025-11-15");
      expect(postCount).toBe(0);

      enqueueFailedCardRating({ day: "2025-11-15", cardId: "c-clear", target: "roast", vote: "good" });
      clearFailedCardRating("2025-11-15", "c-clear", "roast");
      await flushPendingCardRatings("2025-11-15");
      expect(postCount).toBe(0);
    } finally {
      warnSpy.mockRestore();
    }
  });
});
