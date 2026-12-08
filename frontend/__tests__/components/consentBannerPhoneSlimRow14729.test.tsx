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

  it("renders a single slim row above BottomNav (including safe-area inset) with Decline, Accept, and reachable phone Details", async () => {
    await act(async () => {
      root?.render(<ConsentBanner />);
    });

    const banner = host.querySelector('[data-testid="consent-banner"]') as HTMLElement;
    expect(banner).not.toBeNull();
    expect(banner.className).toContain("bottom-[calc(57px+env(safe-area-inset-bottom))]");
    expect(banner.className).toContain("md:bottom-4");
    expect(banner.className).not.toContain("bottom-20");

    // Exposes live banner height on :root so sticky CTAs sit cleanly above it (Call 229).
    expect(document.documentElement.style.getPropertyValue("--consent-banner-height")).toBe("0px");
    jest.spyOn(banner, "getBoundingClientRect").mockReturnValue({
      x: 0,
      y: 560,
      width: 390,
      height: 47,
      top: 560,
      right: 390,
      bottom: 607,
      left: 0,
      toJSON: () => ({}),
    });
    const mobileDetailsProbe = host.querySelector('[data-testid="consent-mobile-details-toggle"]') as HTMLButtonElement;
    await act(async () => {
      mobileDetailsProbe.click();
    });
    expect(document.documentElement.style.getPropertyValue("--consent-banner-height")).toBe("47px");
    await act(async () => {
      mobileDetailsProbe.click();
    });

    const card = host.querySelector('[data-testid="consent-banner-card"]') as HTMLElement;
    expect(card).not.toBeNull();
    expect(card.className).toContain("max-h-[calc(100dvh-73px-env(safe-area-inset-bottom))]");
    expect(card.className).toContain("md:max-h-none");
    expect(card.className).toContain("flex-col");

    const mainRow = host.querySelector('[data-testid="consent-banner"] .flex.flex-row.items-center.justify-between');
    expect(mainRow).not.toBeNull();
    expect(mainRow?.className).toContain("shrink-0");

    const buttons = Array.from(host.querySelectorAll("button"));
    const byText = (label: string) => buttons.find((b) => b.textContent?.trim() === label);
    const decline = byText("Decline")!;
    const accept = byText("Accept")!;
    const mobileDetails = host.querySelector('[data-testid="consent-mobile-details-toggle"]') as HTMLButtonElement;
    const learnMore = byText("Learn more")!;
    const analyticsOnly = byText("Analytics only")!;

    expect(decline).toBeDefined();
    expect(accept).toBeDefined();
    expect(mobileDetails).not.toBeNull();
    expect(mobileDetails.textContent?.trim()).toBe("Details");
    expect(decline.className).not.toContain("hidden");
    expect(accept.className).not.toContain("hidden");
    expect(learnMore.className).toContain("hidden sm:inline-block");
    expect(analyticsOnly.className).toContain("hidden sm:block");

    expect(host.textContent).not.toContain("Privacy Policy");
    await act(async () => {
      mobileDetails.click();
    });
    expect(mobileDetails.textContent?.trim()).toBe("Hide");
    const detailsPanel = host.querySelector('[data-testid="consent-details-panel"]') as HTMLElement;
    expect(detailsPanel).not.toBeNull();
    expect(detailsPanel.className).toContain("overflow-y-auto");
    expect(detailsPanel.className).toContain("min-h-0");
    expect(host.textContent).toContain("Privacy Policy");
    expect(host.textContent).toContain("Google Analytics, with anonymized data");

    await act(async () => {
      decline.click();
      accept.click();
    });
    expect(mockSetConsent).toHaveBeenNthCalledWith(1, "none");
    expect(mockSetConsent).toHaveBeenNthCalledWith(2, "all");
  });
});
