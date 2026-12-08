/** @jest-environment jsdom */
import fs from "fs";
import path from "path";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: jest.fn(),
}));

import CardRatingBar from "@/app/guess/CardRatingBar";
import { measureBottomOcclusionTop, scrollExpandedChoicesIntoView } from "@/lib/guess/revealIntoView";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushUi(rounds = 3): Promise<void> {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

describe("#15129 thumb-down reasons stay in view above bottom overlays", () => {
  const origInnerWidth = window.innerWidth;
  const origInnerHeight = window.innerHeight;
  const origScrollBy = window.scrollBy;
  const origRAF = globalThis.requestAnimationFrame;
  const origCAF = globalThis.cancelAnimationFrame;
  const origFetch = globalThis.fetch;

  let container: HTMLDivElement | null = null;
  let root: Root | null = null;

  beforeEach(() => {
    window.localStorage.clear();
    document.documentElement.style.setProperty("--consent-banner-height", "0px");
    container = document.createElement("div");
    document.body.appendChild(container);
    globalThis.requestAnimationFrame = ((cb: FrameRequestCallback) => {
      cb(0);
      return 1;
    }) as typeof requestAnimationFrame;
    globalThis.cancelAnimationFrame = jest.fn();
    globalThis.fetch = (async () =>
      ({
        ok: true,
        status: 200,
        json: async () => ({ status: "recorded" }),
      }) as unknown as Response) as typeof fetch;
  });

  afterEach(() => {
    if (root) {
      act(() => {
        root?.unmount();
      });
      root = null;
    }
    container?.remove();
    container = null;
    document.documentElement.style.setProperty("--consent-banner-height", "0px");
    Object.defineProperty(window, "innerWidth", { value: origInnerWidth, configurable: true });
    Object.defineProperty(window, "innerHeight", { value: origInnerHeight, configurable: true });
    window.scrollBy = origScrollBy;
    globalThis.requestAnimationFrame = origRAF;
    globalThis.cancelAnimationFrame = origCAF;
    globalThis.fetch = origFetch;
  });

  it("renders >=44px thumbs and expands all four reasons in a compact 2-column grid scrolled above banner + tab bar", async () => {
    Object.defineProperty(window, "innerWidth", { value: 390, configurable: true });
    Object.defineProperty(window, "innerHeight", { value: 664, configurable: true });
    document.documentElement.style.setProperty("--consent-banner-height", "50px");

    const banner = document.createElement("div");
    banner.setAttribute("data-testid", "consent-banner");
    banner.style.position = "fixed";
    banner.getBoundingClientRect = () =>
      ({
        top: 557,
        bottom: 607,
        left: 0,
        right: 390,
        width: 390,
        height: 50,
        x: 0,
        y: 557,
        toJSON: () => ({}),
      }) as DOMRect;
    document.body.appendChild(banner);

    const scrollCalls: Array<{ top?: number }> = [];
    window.scrollBy = jest.fn((opts: ScrollToOptions | number, y?: number) => {
      if (typeof opts === "number") {
        scrollCalls.push({ top: y });
      } else {
        scrollCalls.push({ top: opts.top });
      }
    }) as typeof window.scrollBy;

    root = createRoot(container!);
    await act(async () => {
      root!.render(<CardRatingBar day="2026-12-08" cardId="srv-15129" />);
    });
    await flushUi();

    const upBtn = container!.querySelector<HTMLButtonElement>('[data-testid="rate-card-up"]')!;
    const downBtn = container!.querySelector<HTMLButtonElement>('[data-testid="rate-card-down"]')!;
    expect(upBtn.className).toContain("min-h-[44px]");
    expect(downBtn.className).toContain("min-h-[44px]");

    const barEl = container!.querySelector<HTMLDivElement>('[data-testid="card-rating-bar"]')!;
    barEl.getBoundingClientRect = () =>
      ({
        top: 560,
        bottom: 688,
        left: 16,
        right: 374,
        width: 358,
        height: 128,
        x: 16,
        y: 560,
        toJSON: () => ({}),
      }) as DOMRect;

    await act(async () => {
      downBtn.click();
    });
    await flushUi();

    const expandedBar = container!.querySelector<HTMLDivElement>('[data-testid="card-rating-bar"]')!;
    const reasonsGrid = container!.querySelector<HTMLDivElement>('[data-testid="card-down-reasons"]')!;
    expect(expandedBar).not.toBeNull();
    expect(reasonsGrid.className).toContain("grid-cols-2");
    expect(scrollCalls).toHaveLength(1);
    // occlusionTop = 557, safeBottom = 557 - 12 = 545, bottom = 688 -> delta = 143
    expect(scrollCalls[0].top).toBe(143);

    banner.remove();
  });

  it("scrollExpandedChoicesIntoView handles 375x667 without banner and skips scroll when already clear", () => {
    Object.defineProperty(window, "innerWidth", { value: 375, configurable: true });
    Object.defineProperty(window, "innerHeight", { value: 667, configurable: true });
    const nav = document.createElement("nav");
    nav.style.position = "fixed";
    nav.getBoundingClientRect = () =>
      ({
        top: 610,
        bottom: 667,
        left: 0,
        right: 375,
        width: 375,
        height: 57,
        x: 0,
        y: 610,
        toJSON: () => ({}),
      }) as DOMRect;
    document.body.appendChild(nav);

    expect(measureBottomOcclusionTop(window, document)).toBe(610);

    const scrollSpy = jest.fn();
    window.scrollBy = scrollSpy as typeof window.scrollBy;

    const clearEl = document.createElement("div");
    clearEl.getBoundingClientRect = () =>
      ({ top: 450, bottom: 590, left: 0, right: 375, width: 375, height: 140, x: 0, y: 450, toJSON: () => ({}) }) as DOMRect;
    expect(scrollExpandedChoicesIntoView(clearEl)).toBe(0);
    expect(scrollSpy).not.toHaveBeenCalled();

    const occludedEl = document.createElement("div");
    occludedEl.getBoundingClientRect = () =>
      ({ top: 530, bottom: 650, left: 0, right: 375, width: 375, height: 120, x: 0, y: 530, toJSON: () => ({}) }) as DOMRect;
    // safeBottom = 610 - 12 = 598; delta = 650 - 598 = 52
    expect(scrollExpandedChoicesIntoView(occludedEl)).toBe(52);
    expect(scrollSpy).toHaveBeenCalledWith({ top: 52, behavior: "auto" });

    nav.remove();
  });

  it("class guard: expanding choices under a control invokes scrollExpandedChoicesIntoView and uses light tokens only", () => {
    const barSrc = fs.readFileSync(path.join(process.cwd(), "app/guess/CardRatingBar.tsx"), "utf-8");
    const helperSrc = fs.readFileSync(path.join(process.cwd(), "lib/guess/revealIntoView.ts"), "utf-8");

    expect(barSrc).toContain('from "@/lib/guess/revealIntoView"');
    expect(barSrc).toContain("scrollExpandedChoicesIntoView(");
    expect(barSrc).not.toMatch(/\bdark:/);
    expect(barSrc).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
    expect(helperSrc).toContain("measureBottomOcclusionTop");
    expect(helperSrc).toContain("consent-banner");
  });
});
