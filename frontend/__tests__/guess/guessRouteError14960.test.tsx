/** @jest-environment jsdom */
import { act } from "react";
import { createRoot } from "react-dom/client";
import { ErrorBoundary } from "next/dist/client/components/error-boundary";
import { PathnameContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";

import GlobalError from "@/app/global-error";
import GuessError from "@/app/guess/error";
import GuessLayout from "@/app/guess/layout";
import RodeoPage from "@/app/guess/rodeo/page";
import { usePageTracking } from "@/hooks";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

it("contains a thrown game render and allows one retry while keeping the site header", async () => {
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const renderGame = jest.mocked(usePageTracking);
  const suppressedErrorLog = jest.spyOn(console, "error").mockImplementation(() => {});
  renderGame.mockImplementation(() => { throw new Error("Injected Rodeo render failure"); });

  try {
    await act(async () => {
      root.render(
        <PathnameContext.Provider value="/guess/rodeo">
          <ErrorBoundary errorComponent={GlobalError}>
            <header>Bain Luck</header>
            <GuessLayout>
              <ErrorBoundary errorComponent={GuessError}>
                <RodeoPage />
              </ErrorBoundary>
            </GuessLayout>
          </ErrorBoundary>
        </PathnameContext.Provider>,
      );
    });
    expect(host.querySelector("header")?.textContent).toBe("Bain Luck");
    expect(host.querySelector('[role="alert"]')?.textContent).toBe("The game hit a problem.");
    expect(host.querySelector('a[href="/guess/start"]')?.textContent).toBe("Back to the start");
    expect(host.textContent).not.toContain("An unexpected error occurred.");
    const retry = host.querySelector("button");
    expect(retry?.textContent).toBe("Try again");

    const beforeRetry = renderGame.mock.calls.length;
    await act(async () => { retry?.click(); });
    expect(renderGame.mock.calls.length).toBeGreaterThan(beforeRetry);
    expect(host.querySelector("header")?.textContent).toBe("Bain Luck");
    expect(host.querySelector("button")).toBeNull();
    expect(host.querySelector('a[href="/guess/start"]')).not.toBeNull();
  } finally {
    await act(async () => { root.unmount(); });
    suppressedErrorLog.mockRestore();
    renderGame.mockReset();
    host.remove();
  }
});
