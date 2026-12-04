/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

let mockPathname = "/privacy";
const mockTrack = jest.fn();

jest.mock("next/navigation", () => ({
  usePathname: () => mockPathname,
}));

jest.mock("@/components/Analytics", () => ({
  useAnalyticsContext: () => ({ track: mockTrack }),
}));

import DesktopNav from "@/components/DesktopNav";
import BottomNav from "@/components/BottomNav";
import {
  clearGame,
  hasPlayedTodayGame,
  pacificTodayPackId,
  saveGame,
} from "@/lib/guess/storage";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function renderInto(element: React.ReactElement): Promise<{ host: HTMLDivElement; unmount: () => Promise<void> }> {
  const host = document.createElement("div");
  document.body.appendChild(host);
  let root: Root | null = null;
  await act(async () => {
    root = createRoot(host);
    root.render(element);
  });
  return {
    host,
    unmount: async () => {
      await act(async () => {
        root?.unmount();
      });
      host.remove();
    },
  };
}

describe("Decision 625: A — Play unplayed-today dot in DesktopNav and BottomNav", () => {
  beforeEach(() => {
    window.localStorage.clear();
    mockPathname = "/privacy";
    mockTrack.mockReset();
  });

  it("shows the dot on Play until today's game finishes, then clears live when saved as results", async () => {
    const todayId = pacificTodayPackId();
    expect(hasPlayedTodayGame()).toBe(false);

    const desktop = await renderInto(<DesktopNav />);
    const bottom = await renderInto(<BottomNav />);

    const desktopDot = desktop.host.querySelector('[data-testid="play-unplayed-dot"]') as HTMLElement;
    const bottomDot = bottom.host.querySelector('[data-testid="play-unplayed-dot"]') as HTMLElement;
    expect(desktopDot).not.toBeNull();
    expect(bottomDot).not.toBeNull();
    expect(desktopDot.className).toContain("bg-accent-danger");
    expect(desktopDot.className).not.toContain("bg-accent-brand");
    expect(bottomDot.className).toContain("bg-accent-danger");
    expect(bottomDot.className).not.toContain("bg-accent-brand");
    // /privacy is not in any tab, so Browse or other tabs must not light up by default.
    expect(desktop.host.querySelector(".bg-accent-brand\\/10")).toBeNull();

    // In-progress play still shows the dot until phase reaches "results".
    await act(async () => {
      saveGame({
        packId: todayId,
        phase: "play",
        index: 3,
        turn: 0,
        here: [],
        link: [],
      });
    });
    expect(hasPlayedTodayGame()).toBe(false);
    const inProgressDesktopDot = desktop.host.querySelector('[data-testid="play-unplayed-dot"]') as HTMLElement;
    const inProgressBottomDot = bottom.host.querySelector('[data-testid="play-unplayed-dot"]') as HTMLElement;
    expect(inProgressDesktopDot).not.toBeNull();
    expect(inProgressBottomDot).not.toBeNull();
    expect(inProgressDesktopDot.className).toContain("bg-accent-danger");
    expect(inProgressDesktopDot.className).not.toContain("bg-accent-brand");
    expect(inProgressBottomDot.className).toContain("bg-accent-danger");
    expect(inProgressBottomDot.className).not.toContain("bg-accent-brand");

    // Finishing today's game clears the dot immediately on both navigations.
    await act(async () => {
      saveGame({
        packId: todayId,
        phase: "results",
        index: 14,
        turn: 0,
        here: [],
        link: [],
      });
    });
    expect(hasPlayedTodayGame()).toBe(true);
    expect(desktop.host.querySelector('[data-testid="play-unplayed-dot"]')).toBeNull();
    expect(bottom.host.querySelector('[data-testid="play-unplayed-dot"]')).toBeNull();

    // Clearing today's saved game brings the unplayed dot back.
    await act(async () => {
      clearGame(todayId);
    });
    expect(hasPlayedTodayGame()).toBe(false);
    expect(desktop.host.querySelector('[data-testid="play-unplayed-dot"]')).not.toBeNull();

    await desktop.unmount();
    await bottom.unmount();
  });
});
