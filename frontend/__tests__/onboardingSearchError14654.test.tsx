/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

const mockSearchTeamsByLocation = jest.fn();
const mockSearchTeams = jest.fn();

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), prefetch: jest.fn() }),
}));

jest.mock("@/components/AuthProvider", () => {
  const authValue = {
    user: { uid: "u1", email: "a@b.com", displayName: "Tester" },
    isAuthenticated: true,
    isLoading: false,
    isAuthAvailable: true,
    authError: null,
    signInWithGoogle: jest.fn(async () => {}),
    signInWithApple: jest.fn(async () => {}),
    signOut: jest.fn(async () => {}),
    getToken: jest.fn(async () => "tok"),
  };
  return {
    useAuthContext: () => authValue,
    useOptionalAuthContext: () => authValue,
  };
});

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
  useAnalytics: () => ({ track: jest.fn() }),
}));

jest.mock("@/lib/api", () => ({
  fetchUserPreferences: jest.fn(async () => ({ favorites: [], sport_affinities: {} })),
  searchTeamsByLocation: (...args: unknown[]) => mockSearchTeamsByLocation(...args),
  searchTeams: (...args: unknown[]) => mockSearchTeams(...args),
  submitOnboarding: jest.fn(async () => ({})),
  addFavorite: jest.fn(async () => undefined),
  removeFavorite: jest.fn(async () => undefined),
}));

import OnboardingPage from "@/app/onboarding/page";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushUi(): Promise<void> {
  for (let i = 0; i < 4; i++) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

function setInputValue(input: HTMLInputElement, value: string): void {
  const ReactDOMTest = require("react-dom/test-utils");
  void ReactDOMTest;
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
  setter?.call(input, value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
  input.dispatchEvent(new Event("change", { bubbles: true }));
}

async function advanceSearch(input: HTMLInputElement, value: string): Promise<void> {
  await act(async () => {
    setInputValue(input, value);
  });
  await act(async () => {
    jest.advanceTimersByTime(350);
  });
  await flushUi();
}

async function clickContinue(host: HTMLDivElement): Promise<void> {
  const btn = [...host.querySelectorAll("button")].find((b) =>
    b.textContent?.trim().startsWith("Continue"),
  ) as HTMLButtonElement | undefined;
  if (!btn) throw new Error("Continue button not found");
  await act(async () => {
    btn.click();
  });
  await flushUi();
}

describe("#14654 onboarding search distinguishes failed reads from empty results", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    jest.useFakeTimers();
    mockSearchTeamsByLocation.mockReset();
    mockSearchTeams.mockReset();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    await act(async () => {
      root?.unmount();
    });
    host.remove();
    jest.useRealTimers();
  });

  it("city search: shows error + Try again on failure, and No teams found only on empty success", async () => {
    mockSearchTeamsByLocation.mockRejectedValueOnce(new Error("network down"));

    await act(async () => {
      root?.render(<OnboardingPage />);
    });
    await flushUi();

    const input = host.querySelector("input") as HTMLInputElement;
    await advanceSearch(input, "Atlantis");

    const err = host.querySelector('[data-testid="location-search-error"]');
    expect(err).not.toBeNull();
    expect(err?.textContent).toContain("Couldn't search right now.");
    expect(host.textContent).not.toContain("No teams found for");

    // Retry repeats the same search; an empty 200 answer replaces the error with "No teams found".
    mockSearchTeamsByLocation.mockResolvedValueOnce([]);
    const retryBtn = host.querySelector('[data-testid="location-search-retry"]') as HTMLButtonElement;
    expect(retryBtn.textContent?.trim()).toBe("Try again");
    await act(async () => {
      retryBtn.click();
    });
    await flushUi();

    expect(mockSearchTeamsByLocation).toHaveBeenCalledTimes(2);
    expect(mockSearchTeamsByLocation).toHaveBeenLastCalledWith("Atlantis");
    expect(host.querySelector('[data-testid="location-search-error"]')).toBeNull();
    expect(host.textContent).toContain('No teams found for "Atlantis"');
  });

  it("follow teams (Step 2): shows 'Couldn't load suggestions.' on failure and nothing on empty success", async () => {
    mockSearchTeams.mockRejectedValueOnce(new Error("500")).mockResolvedValueOnce([]);

    await act(async () => {
      root?.render(<OnboardingPage />);
    });
    await flushUi();
    await clickContinue(host);

    const input = host.querySelector("input") as HTMLInputElement;
    await advanceSearch(input, "Cowboys");

    const err = host.querySelector('[data-testid="follow-search-error"]');
    expect(err?.textContent?.trim()).toBe("Couldn't load suggestions.");

    await advanceSearch(input, "Cowboy");
    expect(host.querySelector('[data-testid="follow-search-error"]')).toBeNull();
    expect(host.textContent).not.toContain("Couldn't load suggestions.");
  });

  it("alma mater (Step 3): shows 'Couldn't load suggestions.' on failure and nothing on empty success", async () => {
    mockSearchTeams.mockRejectedValueOnce(new Error("500")).mockResolvedValueOnce([]);

    await act(async () => {
      root?.render(<OnboardingPage />);
    });
    await flushUi();
    await clickContinue(host); // -> Step 2
    await clickContinue(host); // -> Step 3

    const input = host.querySelector("input") as HTMLInputElement;
    await advanceSearch(input, "Duke");

    const err = host.querySelector('[data-testid="school-search-error"]');
    expect(err?.textContent?.trim()).toBe("Couldn't load suggestions.");

    await advanceSearch(input, "Duk");
    expect(host.querySelector('[data-testid="school-search-error"]')).toBeNull();
    expect(host.textContent).not.toContain("Couldn't load suggestions.");
  });

  it("rivals (Step 5): shows 'Couldn't load suggestions.' on failure and nothing on empty success", async () => {
    mockSearchTeams.mockRejectedValueOnce(new Error("500")).mockResolvedValueOnce([]);

    await act(async () => {
      root?.render(<OnboardingPage />);
    });
    await flushUi();
    await clickContinue(host); // -> Step 2
    await clickContinue(host); // -> Step 3
    await clickContinue(host); // -> Step 4
    await clickContinue(host); // -> Step 5

    const input = host.querySelector("input") as HTMLInputElement;
    await advanceSearch(input, "Yankees");

    const err = host.querySelector('[data-testid="rival-search-error"]');
    expect(err?.textContent?.trim()).toBe("Couldn't load suggestions.");

    await advanceSearch(input, "Yankee");
    expect(host.querySelector('[data-testid="rival-search-error"]')).toBeNull();
    expect(host.textContent).not.toContain("Couldn't load suggestions.");
  });
});
