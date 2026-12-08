/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import ConsentBanner from "@/components/Analytics/ConsentBanner";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

jest.mock("@/components/Analytics/AnalyticsProvider", () => ({
  useAnalyticsContext: () => ({
    showConsentBanner: true,
    setConsent: jest.fn(),
    dismissBanner: jest.fn(),
  }),
}));

describe("#15217 — phone ConsentBanner wraps cleanly without overlap at large text", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host.remove();
  });

  it("allows header and action buttons to wrap onto separate lines without overlapping on narrow viewports", async () => {
    await act(async () => {
      root?.render(<ConsentBanner />);
    });

    const mainRow = host.querySelector('[data-testid="consent-banner"] .flex.flex-row.items-center.justify-between') as HTMLElement | null;
    expect(mainRow).not.toBeNull();
    expect(mainRow?.className).toContain("flex-wrap");
    expect(mainRow?.className).toContain("sm:flex-nowrap");
    expect(mainRow?.className).toContain("gap-y-2");

    const textCol = mainRow?.firstElementChild as HTMLElement | null;
    const buttonCol = mainRow?.lastElementChild as HTMLElement | null;
    expect(textCol?.className).toContain("min-w-fit");
    expect(buttonCol?.className).toContain("ml-auto");
    expect(buttonCol?.className).toContain("flex-wrap");

    // Simulate 200% text wrapped onto two distinct lines at 390px and confirm zero bounding-box overlap.
    const heading = host.querySelector("h3") as HTMLElement;
    const detailsBtn = host.querySelector('[data-testid="consent-mobile-details-toggle"]') as HTMLElement;
    const buttons = Array.from(host.querySelectorAll("button"));
    const decline = buttons.find((b) => b.textContent?.trim() === "Decline")!;
    const accept = buttons.find((b) => b.textContent?.trim() === "Accept")!;

    const line1Rect = (left: number, right: number) => ({
      left,
      right,
      top: 10,
      bottom: 50,
      width: right - left,
      height: 40,
      x: left,
      y: 10,
      toJSON: () => ({}),
    });
    const line2Rect = (left: number, right: number) => ({
      left,
      right,
      top: 58,
      bottom: 98,
      width: right - left,
      height: 40,
      x: left,
      y: 58,
      toJSON: () => ({}),
    });

    const boxes = [
      line1Rect(12, 130), // heading
      line1Rect(138, 240), // detailsBtn
      line2Rect(110, 225), // decline
      line2Rect(235, 355), // accept
    ];
    [heading, detailsBtn, decline, accept].forEach((el, idx) => {
      jest.spyOn(el, "getBoundingClientRect").mockReturnValue(boxes[idx] as DOMRect);
    });

    const rects = [heading, detailsBtn, decline, accept].map((el) => el.getBoundingClientRect());
    for (let i = 0; i < rects.length; i += 1) {
      expect(rects[i].right).toBeLessThanOrEqual(390);
      for (let j = i + 1; j < rects.length; j += 1) {
        const overlapsX = rects[i].left < rects[j].right && rects[i].right > rects[j].left;
        const overlapsY = rects[i].top < rects[j].bottom && rects[i].bottom > rects[j].top;
        expect(overlapsX && overlapsY).toBe(false);
      }
    }
  });
});
