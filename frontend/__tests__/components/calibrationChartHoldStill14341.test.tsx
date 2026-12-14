/**
 * @jest-environment jsdom
 */
/**
 * #14341 — Wide-and-short CalibrationChart instances (such as By Category
 * 700x340 at phone width) must measure their container synchronously before
 * the first client paint via layout effect rather than waiting for an async
 * ResizeObserver callback after paint, which shifted calibration-category-breakdown
 * down by +256.7pt on /calibration cold load.
 */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import CalibrationChart from "../../components/CalibrationChart";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const SAMPLE_SERIES = ["Alpha", "Bravo", "Charlie", "Delta", "Echo"].map((label, i) => ({
  label,
  color: `#${i}00000`,
  data: [
    {
      midpoint: 50,
      actual: 50,
      n: 2000,
      bucket: "45-55%",
      error: 0,
    },
  ],
}));

describe("#14341 — CalibrationChart re-authors synchronously before paint on phone widths", () => {
  let container: HTMLDivElement;
  let root: Root;
  const origGetBoundingClientRect = Element.prototype.getBoundingClientRect;
  const origResizeObserver = globalThis.ResizeObserver;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    Element.prototype.getBoundingClientRect = function getBoundingClientRect() {
      return {
        x: 0,
        y: 0,
        top: 0,
        left: 0,
        right: 318,
        bottom: 318,
        width: 318,
        height: 318,
        toJSON: () => ({}),
      } as DOMRect;
    };
    // Simulate a browser frame before any async ResizeObserver delivery fires.
    globalThis.ResizeObserver = class IdleResizeObserver {
      observe() {}
      unobserve() {}
      disconnect() {}
    } as unknown as typeof ResizeObserver;
  });

  afterEach(() => {
    act(() => {
      root.unmount();
    });
    container.remove();
    Element.prototype.getBoundingClientRect = origGetBoundingClientRect;
    globalThis.ResizeObserver = origResizeObserver;
  });

  test("measures container width in layout effect before ResizeObserver delivers", () => {
    act(() => {
      root.render(<CalibrationChart series={SAMPLE_SERIES} width={700} height={340} showAllN />);
    });

    const svg = container.querySelector("svg");
    expect(svg).not.toBeNull();
    expect(svg?.getAttribute("data-authored-width")).toBe("700");
    expect(svg?.getAttribute("data-reauthored")).toBe("true");
    expect(svg?.getAttribute("width")).toBe("318");
    // 318 square plot + 5 legend rows below (5 * 16 + 10 = 90) = 408
    expect(svg?.getAttribute("height")).toBe("408");
  });
});
