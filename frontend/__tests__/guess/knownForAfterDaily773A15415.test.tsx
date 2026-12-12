/** @jest-environment jsdom */
/**
 * #15415 (Ruling 773: A): after today's Daily is played, a player can reach
 * Known For Rodeo from the Play tab via a second tap to the Play menu (`/guess/start`),
 * where the downward pull opens `/guess/known-for-rodeo`, while keeping the game hidden.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

let mockPathname = "/";

jest.mock("next/navigation", () => ({
  usePathname: () => mockPathname,
}));

jest.mock("@/components/Analytics", () => ({
  useAnalyticsContext: () => ({ track: jest.fn() }),
}));

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => null,
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import StartPageClient from "@/app/guess/start/StartPageClient";
import BottomNav from "@/components/BottomNav";
import DesktopNav from "@/components/DesktopNav";
import { pacificTodayPackId, saveGame, savePendingGroup } from "@/lib/guess/storage";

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

function findPlayLink(host: HTMLElement): HTMLAnchorElement | null {
  return (
    Array.from(host.querySelectorAll("a")).find((a) => (a.textContent ?? "").trim() === "Play") ??
    null
  );
}

describe("#15415 Ruling 773: A — second tap on Play opens Play menu after Daily is played", () => {
  beforeEach(() => {
    window.localStorage.clear();
    mockPathname = "/";
  });

  it("after playing today's Daily, first tap lands on /guess and second tap opens /guess/start where pull opens Known For Rodeo", async () => {
    const todayId = pacificTodayPackId();
    saveGame({
      packId: todayId,
      phase: "results",
      index: 14,
      turn: 0,
      here: [],
      link: [],
    });

    // Tap 1 from Discover goes to the Daily result screen (/guess).
    mockPathname = "/";
    const desktopFromHome = await renderInto(<DesktopNav />);
    const bottomFromHome = await renderInto(<BottomNav />);
    expect(findPlayLink(desktopFromHome.host)?.getAttribute("href")).toBe("/guess");
    expect(findPlayLink(bottomFromHome.host)?.getAttribute("href")).toBe("/guess");
    await desktopFromHome.unmount();
    await bottomFromHome.unmount();

    // Tap 2 while on /guess (even with a group code stored) opens /guess/start (Play menu).
    savePendingGroup(todayId, "grp12345");
    mockPathname = "/";
    const desktopGroupFromHome = await renderInto(<DesktopNav />);
    const bottomGroupFromHome = await renderInto(<BottomNav />);
    expect(findPlayLink(desktopGroupFromHome.host)?.getAttribute("href")).toBe("/guess?group=grp12345");
    expect(findPlayLink(bottomGroupFromHome.host)?.getAttribute("href")).toBe("/guess?group=grp12345");
    await desktopGroupFromHome.unmount();
    await bottomGroupFromHome.unmount();

    mockPathname = "/guess";
    const desktopOnGuess = await renderInto(<DesktopNav />);
    const bottomOnGuess = await renderInto(<BottomNav />);
    expect(findPlayLink(desktopOnGuess.host)?.getAttribute("href")).toBe("/guess/start");
    expect(findPlayLink(bottomOnGuess.host)?.getAttribute("href")).toBe("/guess/start");
    await desktopOnGuess.unmount();
    await bottomOnGuess.unmount();

    // On /guess/start after finishing today's Daily, pulling down opens /guess/known-for-rodeo and nothing visibly labels it.
    const startView = await renderInto(<StartPageClient knownForAvailable />);
    const link = startView.host.querySelector<HTMLAnchorElement>("[data-known-for-entry]")!;
    expect(link).not.toBeNull();
    expect(link.getAttribute("href")).toBe("/guess/known-for-rodeo");
    expect(link.className).toContain("sr-only");

    const menu = startView.host.querySelector<HTMLElement>("[data-known-for-menu]")!;
    const open = jest.fn((event: Event) => event.preventDefault());
    link.addEventListener("click", open);

    const dispatchTouch = (type: string, clientX: number, clientY: number) => {
      const event = Object.assign(new Event(type, { bubbles: true, cancelable: true }), {
        touches: [{ identifier: 1, clientX, clientY }],
      });
      menu.dispatchEvent(event);
    };
    menu.scrollTop = 0;
    dispatchTouch("touchstart", 60, 60);
    dispatchTouch("touchmove", 60, 155);
    dispatchTouch("touchend", 60, 155);
    expect(open).toHaveBeenCalledTimes(1);

    await startView.unmount();
  });
});
