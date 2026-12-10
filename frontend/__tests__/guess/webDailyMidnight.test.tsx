/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import DesktopNav from "@/components/DesktopNav";
import BottomNav from "@/components/BottomNav";
import StartPage from "@/app/guess/start/StartPageClient";
import GuessPage from "@/app/guess/GuessPageClient";
import { pacificTodayPackId } from "@/lib/guess/storage";
import { fetchTodayPack } from "@/lib/guess/api";
import type { GamePack } from "@/lib/guess/types";

jest.mock("next/navigation", () => ({ usePathname: () => "/guess" }));
jest.mock("@/components/Analytics", () => ({ useAnalyticsContext: () => ({ track: jest.fn() }) }));
jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));
jest.mock("@/components/AuthProvider", () => ({ useOptionalAuthContext: () => null }));
jest.mock("@/lib/guess/api", () => ({
  ...jest.requireActual("@/lib/guess/api"),
  fetchTodayPack: jest.fn(),
}));
jest.mock("@/app/guess/ChanceGame", () => ({
  __esModule: true,
  default: ({ pack, isToday }: { pack: GamePack; isToday: boolean }) => (
    <label>
      {isToday ? "Current" : "Earlier"} {pack.id}
      <input aria-label="Unfinished answer" />
    </label>
  ),
}));

it("updates the start door and offers the new day without discarding the open game", async () => {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  jest.useFakeTimers({ now: new Date("2030-06-06T06:59:59Z") }); // 23:59:59 Pacific
  const previous = pacificTodayPackId();
  localStorage.setItem(`bainluck_guess_v1:${previous}`, JSON.stringify({ packId: previous, phase: "results" }));
  window.history.replaceState({}, "", "/guess?group=friendgroup");
  (fetchTodayPack as jest.Mock).mockResolvedValue({ day: previous, pack: { id: previous }, is_today: true });
  const host = document.createElement("div");
  const root = createRoot(host);
  try {
    await act(async () => {
      root.render(
        <>
          <DesktopNav />
          <BottomNav />
          <StartPage />
          <GuessPage />
        </>,
      );
    });
    expect(host.querySelector('[data-testid="start-today"]')?.textContent).toBe("See today's game");
    expect(host.querySelector('[data-testid="play-unplayed-dot"]')).toBeNull();
    const input = host.querySelector('input[aria-label="Unfinished answer"]') as HTMLInputElement;
    input.value = "unfinished";
    await act(async () => {
      jest.advanceTimersByTime(1000);
    });
    expect(host.querySelector('[data-testid="start-today"]')?.textContent).toBe("Play today's game");
    expect(host.querySelectorAll('[data-testid="play-unplayed-dot"]').length).toBeGreaterThanOrEqual(2);
    expect(host.textContent).toContain(`Earlier ${previous}`);
    const link = host.querySelector<HTMLAnchorElement>('[data-testid="new-day-link"]')!;
    expect(new URL(link.href).searchParams.get("group")).toBe("friendgroup");
    expect(new URL(link.href).searchParams.has("day")).toBe(false);
    expect(input.value).toBe("unfinished");
  } finally {
    await act(async () => {
      root.unmount();
    });
    localStorage.clear();
    window.history.replaceState({}, "", "/");
    jest.useRealTimers();
  }
});
