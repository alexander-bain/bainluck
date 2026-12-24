/** @jest-environment jsdom */
/**
 * #14960: a file that fails to download must never replace the page.
 *
 * The site loads its analytics and some of its header late. A failed download
 * is thrown while React draws the piece, and the only thing above these pieces
 * that caught it was the whole-page error screen, so one lost analytics file
 * took the header and the page with it.
 *
 * `next/dynamic` is the App Router's own build of it, as in the shipped site.
 * The build jest would load hides a failed file by itself and would pass this
 * test on the broken page.
 */
import { act, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { ErrorBoundary as NextErrorBoundary } from "next/dist/client/components/error-boundary";
import { PathnameContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";

jest.mock("next/dynamic", () => jest.requireActual("next/dist/shared/lib/app-dynamic"));

const asked: string[] = [];
const mockLostFile = (name: string) => {
  asked.push(name);
  throw new Error(`Loading chunk ${name} failed.`);
};
jest.mock("@/components/Analytics/GoogleAnalytics", () => mockLostFile("GoogleAnalytics"));
jest.mock("@/components/Analytics/WebVitalsReporter", () => mockLostFile("WebVitalsReporter"));
jest.mock("@/components/Analytics/ScreenTimingReporter", () => mockLostFile("ScreenTimingReporter"));
jest.mock("@/components/NavigationProgress", () => mockLostFile("NavigationProgress"));
jest.mock("@/components/SearchBar", () => mockLostFile("SearchBar"));
jest.mock("@/components/MobileSearchTrigger", () => mockLostFile("MobileSearchTrigger"));

import GlobalError from "@/app/global-error";
import { TelemetryGate } from "@/components/Analytics/TelemetryGate";
import {
  DeferredMobileSearchTrigger,
  DeferredNavigationProgress,
  DeferredSearchBar,
} from "@/components/layout/DeferredChrome";
import { GA_CONFIG } from "@/lib/analytics";
import { __resetTelemetryConsentForTests, setTelemetryConsent } from "@/lib/analytics/telemetryConsent";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

describe("#14960 a failed download never replaces the page", () => {
  const config = GA_CONFIG as { MEASUREMENT_ID: string | undefined };
  const realId = config.MEASUREMENT_ID;
  let host: HTMLDivElement;
  let root: Root;
  let quiet: jest.SpyInstance;

  beforeEach(() => {
    asked.length = 0;
    quiet = jest.spyOn(console, "error").mockImplementation(() => {});
    config.MEASUREMENT_ID = "G-MADEUP0000";
    window.localStorage.clear();
    __resetTelemetryConsentForTests();
    host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    await act(async () => { root.unmount(); });
    host.remove();
    config.MEASUREMENT_ID = realId;
    quiet.mockRestore();
  });

  async function openPage(late: ReactNode) {
    await act(async () => {
      root.render(
        <PathnameContext.Provider value="/guess/rodeo">
          <NextErrorBoundary errorComponent={GlobalError}>
            <header>Bain Luck {late}</header>
            <main>Card 1 of 10</main>
          </NextErrorBoundary>
        </PathnameContext.Provider>,
      );
    });
  }

  function expectPageStillThere() {
    expect(host.querySelector("header")?.textContent).toContain("Bain Luck");
    expect(host.querySelector("main")?.textContent).toBe("Card 1 of 10");
    expect(host.textContent).not.toContain("Something went wrong");
  }

  it("keeps the page when every analytics file is lost right after the banner is answered", async () => {
    await openPage(<TelemetryGate />);
    expect(asked).toEqual([]);

    await act(async () => { setTelemetryConsent("analytics"); });

    expect([...asked].sort()).toEqual(["GoogleAnalytics", "ScreenTimingReporter", "WebVitalsReporter"]);
    expectPageStillThere();
    expect(host.querySelector("header")?.textContent).toBe("Bain Luck ");
  });

  it("keeps the page when the progress bar's file is lost", async () => {
    await openPage(<DeferredNavigationProgress />);
    expect(asked).toEqual(["NavigationProgress"]);
    expectPageStillThere();
    expect(host.querySelector("header")?.textContent).toBe("Bain Luck ");
  });

  it.each([
    ["the search box", <DeferredSearchBar key="box" compact />, "SearchBar"],
    ["the phone's search button", <DeferredMobileSearchTrigger key="button" />, "MobileSearchTrigger"],
  ])("leaves a link to Search where %s could not load", async (_name, piece, file) => {
    await openPage(piece);
    expect(asked).toEqual([file]);
    expectPageStillThere();
    const link = host.querySelector('header a[href="/search"]');
    expect(link?.textContent).toBe("Search");
  });

  // Last, because the file it brings in stays for any test after it.
  it("still draws the search box itself when its file arrives", async () => {
    await jest.isolateModulesAsync(async () => {
      jest.doMock("@/components/SearchBar", () => ({
        __esModule: true,
        default: ({ compact }: { compact?: boolean }) => <input aria-label={compact ? "Header search" : "Search"} />,
      }));
      const { DeferredSearchBar: Arrives } = await import("@/components/layout/DeferredChrome");
      await openPage(<Arrives compact />);
    });
    expectPageStillThere();
    expect(host.querySelector('header input[aria-label="Header search"]')).not.toBeNull();
    expect(host.querySelector('header a[href="/search"]')).toBeNull();
  });
});
