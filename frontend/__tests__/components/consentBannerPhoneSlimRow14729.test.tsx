/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import ConsentBanner from "@/components/Analytics/ConsentBanner";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const mockSetConsent = jest.fn();

jest.mock("@/components/Analytics/AnalyticsProvider", () => ({
  useAnalyticsContext: () => ({
    showConsentBanner: true,
    setConsent: mockSetConsent,
    dismissBanner: jest.fn(),
  }),
}));

describe("#14729 row 1 — phone ConsentBanner is one slim row above the tab bar", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    mockSetConsent.mockReset();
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

  it("renders a single slim row right above BottomNav with Decline and Accept, hiding desktop details below sm", async () => {
    await act(async () => {
      root?.render(<ConsentBanner />);
    });

    const banner = host.querySelector('[data-testid="consent-banner"]') as HTMLElement;
    expect(banner).not.toBeNull();
    expect(banner.className).toContain("bottom-[57px]");
    expect(banner.className).toContain("md:bottom-4");
    expect(banner.className).not.toContain("bottom-20");

    const mainRow = host.querySelector('[data-testid="consent-banner"] .flex.flex-row.items-center.justify-between');
    expect(mainRow).not.toBeNull();

    const buttons = Array.from(host.querySelectorAll("button"));
    const byText = (label: string) => buttons.find((b) => b.textContent?.trim() === label);
    const decline = byText("Decline")!;
    const accept = byText("Accept")!;
    const learnMore = byText("Learn more")!;
    const analyticsOnly = byText("Analytics only")!;

    expect(decline).toBeDefined();
    expect(accept).toBeDefined();
    expect(decline.className).not.toContain("hidden");
    expect(accept.className).not.toContain("hidden");
    expect(learnMore.className).toContain("hidden sm:inline-block");
    expect(analyticsOnly.className).toContain("hidden sm:block");

    await act(async () => {
      decline.click();
      accept.click();
    });
    expect(mockSetConsent).toHaveBeenNthCalledWith(1, "none");
    expect(mockSetConsent).toHaveBeenNthCalledWith(2, "all");
  });
});
