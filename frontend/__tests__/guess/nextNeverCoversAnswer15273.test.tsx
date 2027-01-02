/** @jest-environment jsdom */
/**
 * On a 375x667 phone with the privacy notice up, "Next card" sat on the big percentage (#15273).
 * jsdom lays nothing out, so each case gives the sizes a phone would.
 */
import { readFileSync } from "fs";
import { join } from "path";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { PinnedNext } from "@/app/guess/PinnedNext";
import { scrollForAnswer } from "@/lib/guess/keepInView";
import { GAME_STICKY_CTA_CLASS } from "@/app/guess/playStyles";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const BUTTON = 52;
const TAB_BAR = 57;
const NOTICE = 50;

/** Where the lowest percentage or explanation ends, from the top of the page. */
let answerEnds = 0;
let scrolled = 0;
/** Where the button is on the page when it isn't pinned. */
let ownPlace = 0;
/** Where the panel with the answer starts, when that is higher than its first percentage. */
let panelStarts: number | null = null;
/** The board of scores: how tall it is, and whether the answer is drawn above it. Null: no board. */
let board: { height: number; answerFirst: boolean } | null = null;
let scrollBy: jest.Mock;
let host: HTMLDivElement;
let root: Root;

const setNotice = (height: number) => document.documentElement.style.setProperty("--consent-banner-height", `${height}px`);
const noticeHeight = () => Number.parseFloat(document.documentElement.style.getPropertyValue("--consent-banner-height")) || 0;
const box = (top: number, bottom: number) =>
  ({ top, bottom, left: 0, right: 300, width: 300, height: bottom - top, x: 0, y: top, toJSON: () => "" }) as DOMRect;

function screen(height: number, what: "world-number" | "row-percent" | "context" | "choices" = "world-number") {
  Object.defineProperty(window, "innerHeight", { value: height, configurable: true });
  act(() => {
    root.render(
      <>
      {board && <div data-testid="board" style={{ position: "sticky", top: 56 }} />}
      <section style={board?.answerFirst ? { order: -9999 } : undefined}>
        <p data-testid={what}>60% chance</p>
        <PinnedNext testId="next">
          <button type="button">Next card</button>
        </PinnedNext>
      </section>
      </>,
    );
  });
}
const pinned = () => !host.querySelector('[data-testid="next"]')!.className.split(" ").includes("!static");

beforeEach(() => {
  scrolled = 0;
  ownPlace = 0;
  board = null;
  panelStarts = null;
  scrollBy = jest.fn();
  Object.defineProperty(window, "scrollBy", { value: scrollBy, configurable: true });
  Object.defineProperty(window, "scrollY", { get: () => scrolled, configurable: true });
  jest.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
    if (this.getAttribute("data-testid") === "next") return box(ownPlace - scrolled, ownPlace + BUTTON - scrolled);
    // Stuck under the site's header, wherever the page is.
    if (this.getAttribute("data-testid") === "board") return box(56, 56 + board!.height);
    if (this.tagName === "SECTION" && panelStarts !== null) return box(panelStarts - scrolled, answerEnds - scrolled);
    return box(answerEnds - 60 - scrolled, answerEnds - scrolled);
  });
  const real = window.getComputedStyle.bind(window);
  jest.spyOn(window, "getComputedStyle").mockImplementation((el, pseudo) =>
    el.getAttribute("data-testid") === "next"
      ? ({ bottom: `${TAB_BAR + noticeHeight() + 8}px` } as CSSStyleDeclaration)
      : real(el, pseudo),
  );
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  document.documentElement.removeAttribute("style");
  jest.restoreAllMocks();
});

describe("the button under an answer", () => {
  it.each([
    [540, "360x540"],
    [553, "375x553"],
    [667, "375x667"],
  ])("is pinned at %i px tall only when the percentage clears it (%s)", (height) => {
    setNotice(NOTICE);
    const buttonTop = height - TAB_BAR - NOTICE - 8 - BUTTON;
    answerEnds = buttonTop - 8;
    screen(height);
    expect(pinned()).toBe(true);
    answerEnds = buttonTop - 7;
    screen(height);
    expect(pinned()).toBe(false);
  });

  it.each(["world-number", "row-percent", "context", "choices"] as const)("keeps off %s", (what) => {
    setNotice(NOTICE);
    answerEnds = 530;
    screen(667, what);
    expect(pinned()).toBe(false);
  });

  it("goes back to being pinned when the notice is dismissed, and steps aside when it appears", async () => {
    answerEnds = 530;
    screen(667);
    expect(pinned()).toBe(true);
    await act(async () => setNotice(NOTICE));
    expect(pinned()).toBe(false);
    await act(async () => setNotice(0));
    expect(pinned()).toBe(true);
  });

  it("gives the same answer wherever the page is scrolled to, so it never flips under a finger", () => {
    setNotice(NOTICE);
    answerEnds = 530;
    scrolled = 200;
    screen(667);
    expect(pinned()).toBe(false);
  });

  it("comes on screen as the answer comes up, when the whole answer stays on screen too", () => {
    answerEnds = 480;
    ownPlace = 540;
    screen(553);
    expect(pinned()).toBe(false);
    expect(scrollBy).toHaveBeenCalledTimes(1);
    expect(scrollBy.mock.calls[0][0].top).toBe(540 + BUTTON + 8 - 553);
  });

  it("leaves the page alone when the button and the whole answer don't fit together", () => {
    answerEnds = 700;
    ownPlace = 1300;
    screen(553);
    expect(pinned()).toBe(false);
    expect(scrollBy).not.toHaveBeenCalled();
  });

  it("goes back up to an answer that starts above the screen, where the question left the page", () => {
    answerEnds = 200;
    scrolled = 285;
    screen(667);
    expect(pinned()).toBe(true);
    expect(scrollBy.mock.calls[0][0].top).toBe(200 - 60 - 285 - 8);
  });

  it.each([
    [false, 56 + 66],
    [true, 0],
  ])("clears the stuck board of scores on the way back up only when the board is above it (answer first: %s)", (answerFirst, lid) => {
    board = { height: 66, answerFirst };
    answerEnds = 300;
    // The answer's first line is higher than the stuck board, so where it is now says nothing.
    scrolled = 230;
    screen(667);
    expect(scrollBy.mock.calls[0]?.[0].top ?? 0).toBe(Math.min(0, 300 - 60 - 230 - 8 - lid));
  });

  it("keeps whatever the panel opens with on screen, though no screen names that line the same", () => {
    // A question from a friend: a verdict and a comparison above the first percentage. The button
    // and the percentages alone would fit, and moving that far would hide both lines.
    panelStarts = 74;
    answerEnds = 480;
    ownPlace = 577;
    screen(553);
    expect(pinned()).toBe(false);
    expect(scrollBy).not.toHaveBeenCalled();
  });

  it("steps aside at any width: a phone on its side is as wide as a small tablet", () => {
    Object.defineProperty(window, "innerWidth", { value: 844, configurable: true });
    answerEnds = 407;
    screen(390);
    expect(pinned()).toBe(false);
    expect(host.querySelector('[data-testid="next"]')!.className).not.toContain("max-md:static");
  });

  it("shows the button too when both fit, and never gives up the answer's first line for it", () => {
    const clear = { top: 60, bottom: 420 };
    // All of it fits as it is, or with a move.
    expect(scrollForAnswer(100, { top: 350, bottom: 402 }, clear)).toBe(0);
    expect(scrollForAnswer(100, { top: 370, bottom: 422 }, clear)).toBe(10);
    // They don't fit together: the answer from its first line.
    expect(scrollForAnswer(100, { top: 440, bottom: 492 }, clear)).toBe(0);
    expect(scrollForAnswer(100, { top: 560, bottom: 612 }, clear)).toBe(0);
    expect(scrollForAnswer(-100, { top: 360, bottom: 412 }, clear)).toBe(-168);
  });

  it("never moves the page later, under someone who is reading", async () => {
    answerEnds = 530;
    ownPlace = 640;
    screen(667);
    expect(pinned()).toBe(true);
    await act(async () => setNotice(NOTICE));
    expect(pinned()).toBe(false);
    expect(scrollBy).not.toHaveBeenCalled();
  });

  it("is the same pinned button as everywhere else in the game when nothing is in its way", () => {
    answerEnds = 100;
    screen(667);
    expect(host.querySelector('[data-testid="next"]')!.className).toBe(GAME_STICKY_CTA_CLASS);
  });

  it("is what every answer screen uses: none pins a button by itself", () => {
    const source = (file: string) => readFileSync(join(__dirname, "../../app/guess", file), "utf8");
    const reveal = source("DailyCard.tsx").split('if (game.phase === "reveal")')[1];
    for (const code of [reveal, source("OneQuestion.tsx"), source("AdOpenerCard.tsx"), source("FriendCard.tsx")]) {
      expect(code).toContain("<PinnedNext");
      expect(code).not.toContain("GAME_STICKY_CTA_CLASS");
    }
    expect(source("CardReveal.tsx")).toContain('data-testid="row-percent"');
  });

  it("still steps aside at 375x667 when WebKit reports bottom: auto on !static while fixed bars are visible", () => {
    const prevGetStyle = window.getComputedStyle;
    const nav = document.createElement("nav");
    nav.setAttribute("aria-label", "Mobile navigation");
    const banner = document.createElement("div");
    banner.setAttribute("data-testid", "consent-banner");
    document.body.append(nav, banner);

    jest.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      if (this === nav) return box(610, 667);
      if (this === banner) return box(667, 751); // mid slide-up animation below viewport fold
      if (this.getAttribute("data-testid") === "next") return box(ownPlace - scrolled, ownPlace + BUTTON - scrolled);
      return box(answerEnds - 60 - scrolled, answerEnds - scrolled);
    });
    jest.spyOn(window, "getComputedStyle").mockImplementation((el, pseudo) => {
      if (el === nav || el === banner) return { position: "fixed" } as CSSStyleDeclaration;
      if (el.getAttribute("data-testid") === "next") return { bottom: "auto" } as CSSStyleDeclaration;
      return prevGetStyle.call(window, el, pseudo);
    });

    try {
      // 667 - (57 nav + 84 banner + 8 margin) - 52 button = 466; answer ends at 470 -> must unpin.
      answerEnds = 470;
      screen(667);
      expect(pinned()).toBe(false);

      // Answer ending at 450 clears 466 - 8 margin -> may stay pinned.
      answerEnds = 450;
      screen(667);
      expect(pinned()).toBe(true);
    } finally {
      nav.remove();
      banner.remove();
    }
  });
});
