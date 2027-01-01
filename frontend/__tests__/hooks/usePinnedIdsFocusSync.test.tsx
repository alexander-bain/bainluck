/**
 * @jest-environment jsdom
 */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

const mockAuthState = {
  isAuthenticated: true,
  isLoading: false,
  user: { uid: "acct-a" } as { uid: string } | null,
};

jest.mock("@/components/AuthProvider", () => ({
  useAuthContext: () => mockAuthState,
}));

const mockFetchUserPins = jest.fn();
const mockAddPin = jest.fn();
const mockRemovePin = jest.fn();

jest.mock("@/lib/api", () => ({
  fetchUserPins: (...args: unknown[]) => mockFetchUserPins(...args),
  addPin: (...args: unknown[]) => mockAddPin(...args),
  removePin: (...args: unknown[]) => mockRemovePin(...args),
}));

jest.mock("@/lib/analytics/followPin", () => ({
  trackPinItem: jest.fn(),
}));
jest.mock("@/lib/accountPitchMoments", () => ({
  notifyAnonymousFirstPin: jest.fn(),
}));
jest.mock("@/lib/funnelCount", () => ({
  recordFirstFollowOnce: jest.fn(),
}));
jest.mock("@/lib/accountSaveNotice", () => ({
  saveToAccount: ({ send }: { send: () => Promise<unknown> }) => send(),
}));

import { PIN_RESYNC_MIN_INTERVAL_MS, usePinnedIds, type UsePinnedIdsResult } from "@/hooks/usePinnedIds";
import { resolveScope } from "@/lib/clientPrincipal";
import { parseIds } from "@/lib/pinnedIds";
import { bucketKeyFor, type BucketPolicy } from "@/lib/principalStorage";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const POLICY: BucketPolicy = { base: "bainluck_pinnedEvents" };
const BUCKET_A = bucketKeyFor(POLICY, resolveScope({ isLoading: false, isAuthenticated: true, uid: "acct-a" }))!;
const BUCKET_B = bucketKeyFor(POLICY, resolveScope({ isLoading: false, isAuthenticated: true, uid: "acct-b" }))!;

let latest: UsePinnedIdsResult | null = null;
let host: HTMLDivElement | null = null;
let root: Root | null = null;

function Harness() {
  latest = usePinnedIds(POLICY, "event", "events", 6);
  return <div data-testid="pins">{latest.pinnedIds.join(",")}</div>;
}

async function flush(ticks = 6) {
  for (let i = 0; i < ticks; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

function setVisibility(state: DocumentVisibilityState) {
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    value: state,
  });
}

describe("usePinnedIds cross-device tab focus / visibility sync", () => {
  beforeEach(() => {
    jest.useFakeTimers();
    jest.setSystemTime(new Date("2024-07-10T12:00:00Z"));
    window.localStorage.clear();
    mockAuthState.isAuthenticated = true;
    mockAuthState.isLoading = false;
    mockAuthState.user = { uid: "acct-a" };
    mockFetchUserPins.mockReset();
    mockAddPin.mockReset();
    mockRemovePin.mockReset();
    mockAddPin.mockResolvedValue({ ok: true });
    mockRemovePin.mockResolvedValue({ ok: true });
    setVisibility("visible");
    latest = null;
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root!.unmount();
      });
      root = null;
    }
    host?.remove();
    host = null;
    jest.useRealTimers();
  });

  it("refreshes cross-device additions and removals on visibility return and updates localStorage cache", async () => {
    mockFetchUserPins
      .mockResolvedValueOnce({ events: [101], futures: [] })
      .mockResolvedValueOnce({ events: [101, 202], futures: [] })
      .mockResolvedValueOnce({ events: [202], futures: [] });

    await act(async () => {
      root!.render(<Harness />);
    });
    await flush();
    expect(latest!.pinnedIds).toEqual([101]);
    expect(parseIds(window.localStorage.getItem(BUCKET_A))).toEqual([101]);

    // Hidden event must never trigger a fetch.
    setVisibility("hidden");
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await flush();
    expect(mockFetchUserPins).toHaveBeenCalledTimes(1);

    // Returning after throttle window pulls cross-device addition.
    jest.advanceTimersByTime(PIN_RESYNC_MIN_INTERVAL_MS + 1);
    setVisibility("visible");
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await flush();
    expect(mockFetchUserPins).toHaveBeenCalledTimes(2);
    expect(latest!.pinnedIds).toEqual([101, 202]);
    expect(parseIds(window.localStorage.getItem(BUCKET_A))).toEqual([101, 202]);

    // Window focus after throttle window pulls cross-device removal.
    jest.advanceTimersByTime(PIN_RESYNC_MIN_INTERVAL_MS + 1);
    await act(async () => {
      window.dispatchEvent(new Event("focus"));
    });
    await flush();
    expect(mockFetchUserPins).toHaveBeenCalledTimes(3);
    expect(latest!.pinnedIds).toEqual([202]);
    expect(parseIds(window.localStorage.getItem(BUCKET_A))).toEqual([202]);
  });

  it("throttles rapid focus and visibility events within 15 seconds", async () => {
    mockFetchUserPins.mockResolvedValue({ events: [101], futures: [] });

    await act(async () => {
      root!.render(<Harness />);
    });
    await flush();
    expect(mockFetchUserPins).toHaveBeenCalledTimes(1);

    // Multiple events right away and at +14,999ms are skipped.
    await act(async () => {
      window.dispatchEvent(new Event("focus"));
      document.dispatchEvent(new Event("visibilitychange"));
    });
    jest.advanceTimersByTime(PIN_RESYNC_MIN_INTERVAL_MS - 1);
    await act(async () => {
      window.dispatchEvent(new Event("focus"));
    });
    await flush();
    expect(mockFetchUserPins).toHaveBeenCalledTimes(1);

    // Exactly at +15,000ms, the next focus event re-syncs.
    jest.advanceTimersByTime(1);
    await act(async () => {
      window.dispatchEvent(new Event("focus"));
    });
    await flush();
    expect(mockFetchUserPins).toHaveBeenCalledTimes(2);
  });

  it("skips re-sync while an optimistic mutation is in flight and discards a racing stale read", async () => {
    mockFetchUserPins.mockResolvedValueOnce({ events: [10], futures: [] });

    let resolveAdd!: () => void;
    mockAddPin.mockImplementationOnce(
      () =>
        new Promise<void>((res) => {
          resolveAdd = res;
        }),
    );

    await act(async () => {
      root!.render(<Harness />);
    });
    await flush();
    expect(latest!.pinnedIds).toEqual([10]);

    // Start optimistic pin(20) whose network call stays in flight.
    await act(async () => {
      latest!.pin(20);
    });
    expect(latest!.pinnedIds).toEqual([10, 20]);

    // Advance past throttle and trigger focus while pin(20) is still in flight -> skipped!
    jest.advanceTimersByTime(PIN_RESYNC_MIN_INTERVAL_MS + 100);
    await act(async () => {
      window.dispatchEvent(new Event("focus"));
    });
    await flush();
    expect(mockFetchUserPins).toHaveBeenCalledTimes(1);

    // Finish addPin(20); now a focus re-sync starts, but before it resolves, unpin(10) starts.
    await act(async () => {
      resolveAdd();
    });
    await flush();

    let resolveStaleFetch!: (val: { events: number[]; futures: number[] }) => void;
    mockFetchUserPins.mockImplementationOnce(
      () =>
        new Promise((res) => {
          resolveStaleFetch = res;
        }),
    );
    let resolveRemove!: () => void;
    mockRemovePin.mockImplementationOnce(
      () =>
        new Promise<void>((res) => {
          resolveRemove = res;
        }),
    );

    jest.advanceTimersByTime(PIN_RESYNC_MIN_INTERVAL_MS + 100);
    await act(async () => {
      window.dispatchEvent(new Event("focus"));
    });
    expect(mockFetchUserPins).toHaveBeenCalledTimes(2);

    await act(async () => {
      latest!.unpin(10);
    });
    expect(latest!.pinnedIds).toEqual([20]);

    // Stale server fetch resolves with [10, 20] while unpin(10) is in flight -> must NOT overwrite!
    await act(async () => {
      resolveStaleFetch({ events: [10, 20], futures: [] });
    });
    await flush();
    expect(latest!.pinnedIds).toEqual([20]);
    expect(parseIds(window.localStorage.getItem(BUCKET_A))).toEqual([20]);

    await act(async () => {
      resolveRemove();
    });
    await flush();
  });

  it("discards in-flight re-sync from principal A after switching to principal B and skips anonymous focus sync", async () => {
    mockFetchUserPins.mockResolvedValueOnce({ events: [1], futures: [] });

    await act(async () => {
      root!.render(<Harness />);
    });
    await flush();
    expect(latest!.pinnedIds).toEqual([1]);

    let resolveFetchA!: (val: { events: number[]; futures: number[] }) => void;
    mockFetchUserPins
      .mockImplementationOnce(
        () =>
          new Promise((res) => {
            resolveFetchA = res;
          }),
      )
      .mockResolvedValueOnce({ events: [999], futures: [] });

    // Start focus re-sync for A.
    jest.advanceTimersByTime(PIN_RESYNC_MIN_INTERVAL_MS + 100);
    await act(async () => {
      window.dispatchEvent(new Event("focus"));
    });
    expect(mockFetchUserPins).toHaveBeenCalledTimes(2);

    // Switch principal A -> B before A's focus response arrives.
    mockAuthState.user = { uid: "acct-b" };
    await act(async () => {
      root!.render(<Harness />);
    });
    await flush();
    expect(latest!.pinnedIds).toEqual([999]);
    expect(parseIds(window.localStorage.getItem(BUCKET_B))).toEqual([999]);

    // A's late response resolves -> must NOT contaminate B's state or storage bucket.
    await act(async () => {
      resolveFetchA({ events: [777], futures: [] });
    });
    await flush();
    expect(latest!.pinnedIds).toEqual([999]);
    expect(parseIds(window.localStorage.getItem(BUCKET_B))).toEqual([999]);

    // Signed-out anonymous user never triggers server pin fetches on focus.
    const callsBeforeAnon = mockFetchUserPins.mock.calls.length;
    mockAuthState.isAuthenticated = false;
    mockAuthState.user = null;
    await act(async () => {
      root!.render(<Harness />);
    });
    jest.advanceTimersByTime(PIN_RESYNC_MIN_INTERVAL_MS * 2);
    await act(async () => {
      window.dispatchEvent(new Event("focus"));
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await flush();
    expect(mockFetchUserPins).toHaveBeenCalledTimes(callsBeforeAnon);
  });
});
