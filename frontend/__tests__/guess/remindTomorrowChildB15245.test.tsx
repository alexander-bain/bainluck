/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import type { GamePack } from "@/lib/guess/types";

jest.mock("next/navigation", () => ({
  __esModule: true,
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), prefetch: jest.fn() }),
}));

jest.mock("@/hooks", () => ({
  __esModule: true,
  usePageTracking: () => undefined,
  useScrollDepth: () => undefined,
  useEngagementTime: () => undefined,
}));

jest.mock("@/lib/funnelCount", () => ({
  __esModule: true,
  recordFunnelStep: () => undefined,
  checkAndRecordFunnelReturn: () => undefined,
  recordGuessFirstDayFact: () => false,
  flushFunnelCounts: async () => undefined,
}));

jest.mock("@/lib/firebase", () => ({
  __esModule: true,
  preloadFirebaseAuth: jest.fn().mockResolvedValue(undefined),
  BACKEND_AUTH_KEY: "bainluck_backendAuth",
  getIdTokenAfterAuthReady: jest.fn().mockResolvedValue("tok-maya"),
}));

interface MockAuthState {
  user: null | { uid: string };
  isAuthenticated: boolean;
  isLoading: boolean;
  isAuthAvailable: boolean;
  authError: string | null;
  signInWithGoogle: jest.Mock;
  signInWithApple: jest.Mock;
  signOut: jest.Mock;
  getToken: jest.Mock;
}

let mockAuth: MockAuthState;

jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useOptionalAuthContext: () => mockAuth,
}));

import ChanceGame from "@/app/guess/ChanceGame";
import { SHOW_WEBSITE_DAILY_EMAIL_REMINDER } from "@/app/guess/BackTomorrowChecklist";
import PrivacyPage from "@/app/privacy/page";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const SAMPLE_PACK: GamePack = {
  id: "2025-11-15",
  code: "t3",
  asOf: "Afternoon edition",
  perRound: 1,
  steps: [{ name: "Warm-up", how: "Tap above or below 50%." }],
  topics: ["Tech"],
  cards: [
    {
      id: "c-15245-b",
      kind: "side",
      flavor: "side",
      ours: false,
      topic: "Tech",
      emoji: "🤖",
      prompt: "Will Apex Robotics ship HomeBot this year?",
      short: "HomeBot ships",
      context: "Apex Robotics is racing two rivals to ship a home assistant.",
      extras: [],
      answer: 62,
    },
  ],
};

async function flushUi(rounds = 6): Promise<void> {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

describe("#15245 Child B — Remind me tomorrow in Decision 728 checklist", () => {
  let container: HTMLDivElement | null = null;
  let root: Root | null = null;
  const origFetch = globalThis.fetch;
  const origMatchMedia = window.matchMedia;
  const origScrollTo = window.scrollTo;

  let patchCalls: Array<{ oddly_fun?: boolean }>;
  let preferencesRequests: Array<{ method: string; url: string }>;
  let serverOddlyFun: boolean;
  let failNextPatch: boolean;
  let nextPatchBodyOverride: Record<string, unknown> | null;
  let deferredPatchResolve: ((val: unknown) => void) | null;

  function makeAuth(signedIn: boolean, showDailyEmailReminder = true): MockAuthState {
    const authObj: MockAuthState = {
      user: signedIn ? { uid: "u-maya" } : null,
      isAuthenticated: signedIn,
      isLoading: false,
      isAuthAvailable: true,
      authError: null,
      signInWithGoogle: jest.fn(async () => {
        mockAuth = { ...mockAuth, user: { uid: "u-maya" }, isAuthenticated: true };
        await act(async () => {
          root!.render(
            <ChanceGame
              pack={SAMPLE_PACK}
              isLegacyPack={false}
              isToday={true}
              showDailyEmailReminder={showDailyEmailReminder}
            />,
          );
        });
      }),
      signInWithApple: jest.fn(async () => {
        mockAuth = { ...mockAuth, user: { uid: "u-maya" }, isAuthenticated: true };
        await act(async () => {
          root!.render(
            <ChanceGame
              pack={SAMPLE_PACK}
              isLegacyPack={false}
              isToday={true}
              showDailyEmailReminder={showDailyEmailReminder}
            />,
          );
        });
      }),
      signOut: jest.fn(),
      getToken: jest.fn(async () => (mockAuth.isAuthenticated ? "tok-maya" : null)),
    };
    return authObj;
  }

  beforeEach(() => {
    window.localStorage.clear();
    patchCalls = [];
    preferencesRequests = [];
    serverOddlyFun = false;
    failNextPatch = false;
    nextPatchBodyOverride = null;
    deferredPatchResolve = null;
    mockAuth = makeAuth(false);
    window.matchMedia = (() => ({
      matches: false,
      addEventListener: () => {},
      removeEventListener: () => {},
    })) as unknown as typeof window.matchMedia;
    window.scrollTo = jest.fn();

    globalThis.fetch = jest.fn(async (url: string, init?: RequestInit) => {
      const s = String(url);
      if (s.includes("/api/me/preferences")) {
        preferencesRequests.push({ method: (init?.method ?? "GET").toUpperCase(), url: s });
      }
      if (s.includes("/api/me/preferences/email") && (init?.method ?? "").toUpperCase() === "PATCH") {
        const parsed = JSON.parse(String(init?.body ?? "{}")) as { oddly_fun?: boolean };
        patchCalls.push(parsed);
        if (failNextPatch) {
          failNextPatch = false;
          return {
            ok: false,
            status: 500,
            json: async () => ({ detail: "Server unavailable" }),
          };
        }
        if (nextPatchBodyOverride !== null) {
          const override = nextPatchBodyOverride;
          nextPatchBodyOverride = null;
          return {
            ok: true,
            status: 200,
            json: async () => override,
          };
        }
        if (deferredPatchResolve === undefined) {
          // unused
        }
        if (typeof parsed.oddly_fun === "boolean") {
          serverOddlyFun = parsed.oddly_fun;
        }
        return {
          ok: true,
          status: 200,
          json: async () => ({
            status: "updated",
            email_preferences: { oddly_fun: serverOddlyFun },
          }),
        };
      }
      if (s.includes("/api/me/preferences")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            home_location: null,
            sport_affinities: {},
            onboarding_completed: false,
            favorites: [],
            email_preferences: { oddly_fun: serverOddlyFun },
          }),
        };
      }
      if (s.includes("/api/guess/board")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            day: SAMPLE_PACK.id,
            edition_code: SAMPLE_PACK.code,
            steps: SAMPLE_PACK.steps.map((st) => ({ name: st.name })),
            page: 1,
            page_size: 20,
            total_count: 2,
            total_pages: 1,
            me: {
              entry_id: 100,
              rank: 1,
              nickname: "Maya",
              points: 165,
              step_points: [165],
              step_labels: ["1/1"],
              total_time_seconds: 10,
            },
            entries: [
              {
                entry_id: 100,
                rank: 1,
                nickname: "Maya",
                points: 165,
                step_points: [165],
                step_labels: ["1/1"],
                total_time_seconds: 10,
              },
              {
                entry_id: 101,
                rank: 2,
                nickname: "Devon",
                points: 140,
                step_points: [140],
                step_labels: ["1/1"],
                total_time_seconds: 12,
              },
            ],
          }),
        };
      }
      if (s.includes("/api/guess/me/games")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ games: [], daily_played: false }),
        };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({
          day: SAMPLE_PACK.id,
          mode: mockAuth.isAuthenticated ? "account" : "guest",
          stage: "first_session",
          pct: null,
          basis: "",
          asks_accepted: [],
        }),
      };
    }) as unknown as typeof fetch;

    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root!.unmount();
      });
    }
    container?.remove();
    container = null;
    root = null;
    globalThis.fetch = origFetch;
    window.matchMedia = origMatchMedia;
    window.scrollTo = origScrollTo;
  });

  async function renderResultsAndOpenChecklist(showDailyEmailReminder?: boolean) {
    saveBetCheckAnswer("no");
    const me = {
      ...emptyEntry(SAMPLE_PACK, "Maya", "here"),
      entryId: 100,
      guesses: [fullGuess(SAMPLE_PACK.cards[0])],
      times: [10],
    };
    saveGame({
      packId: SAMPLE_PACK.id,
      phase: "results",
      index: 0,
      turn: 0,
      here: [me],
      link: [],
      groupCode: null,
    });
    await act(async () => {
      root!.render(
        <ChanceGame
          pack={SAMPLE_PACK}
          isLegacyPack={false}
          isToday={true}
          showDailyEmailReminder={showDailyEmailReminder}
        />,
      );
    });
    await flushUi();

    await act(async () => {
      container!.querySelector<HTMLButtonElement>('[data-testid="return-self-yes"]')!.click();
    });
    await flushUi();
  }

  it("Call 265 — ships switched OFF by default: no reminder UI, no preference requests, no privacy row, ordinary Sign in intact", async () => {
    expect(SHOW_WEBSITE_DAILY_EMAIL_REMINDER).toBe(false);

    // 1. Signed-out default render (without override)
    mockAuth = makeAuth(false, false);
    await renderResultsAndOpenChecklist();

    expect(container!.querySelector('[data-testid="checklist-reminder-section"]')).toBeNull();
    expect(container!.querySelector('[data-testid="checklist-reminder-label"]')).toBeNull();
    expect(container!.querySelector('[data-testid="checklist-remind-apple"]')).toBeNull();
    expect(container!.querySelector('[data-testid="checklist-remind-google"]')).toBeNull();
    expect(container!.querySelector('[data-testid="checklist-remind-on"]')).toBeNull();
    expect(container!.querySelector('[data-testid="checklist-btn-sign-in"]')).not.toBeNull();
    expect(container!.querySelector('[data-testid="results-sign-in-ask"]')).not.toBeNull();
    expect(preferencesRequests).toHaveLength(0);

    // 2. Signed-in default render (without override) still sends zero preference reads or writes
    mockAuth = makeAuth(true, false);
    await act(async () => {
      root!.unmount();
    });
    container!.remove();
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    await renderResultsAndOpenChecklist();

    expect(container!.querySelector('[data-testid="checklist-reminder-section"]')).toBeNull();
    expect(container!.querySelector('[data-testid="checklist-remind-on"]')).toBeNull();
    expect(container!.querySelector('[data-testid="checklist-remind-off"]')).toBeNull();
    expect(preferencesRequests).toHaveLength(0);

    // 3. /privacy hides the daily-email row while the switch is off
    await act(async () => {
      root!.render(<PrivacyPage />);
    });
    const signInHeading = Array.from(container!.querySelectorAll("h2")).find(
      (el) => el.textContent === "If you sign in",
    );
    expect(signInHeading).toBeDefined();
    expect(signInHeading!.parentElement!.textContent).not.toContain(
      "The daily email, if you ask for it,",
    );
  });

  it("regular Sign in leaves oddly_fun off and hides duplicate account prompt in ResultsMoreWaysPanel", async () => {
    await renderResultsAndOpenChecklist(true);

    expect(container!.querySelector('[data-testid="results-sign-in-ask"]')).toBeNull();
    expect(container!.querySelector('[data-testid="checklist-reminder-label"]')?.textContent).toBe(
      "One email a day from Pure Luck",
    );

    const signInBtn = container!.querySelector<HTMLButtonElement>('[data-testid="checklist-btn-sign-in"]')!;
    await act(async () => {
      signInBtn.click();
    });
    await flushUi();

    expect(patchCalls).toHaveLength(0);
    expect(serverOddlyFun).toBe(false);
    expect(container!.querySelector('[data-testid="checklist-remind-on"]')).not.toBeNull();
    expect(container!.querySelector('[data-testid="checklist-reminder-confirmed"]')).toBeNull();
  });

  it("signed-out Apple reminder action signs in, sends one opt-in PATCH, and confirms pureluck@bainluck.com only after server response", async () => {
    await renderResultsAndOpenChecklist(true);

    await act(async () => {
      container!.querySelector<HTMLButtonElement>('[data-testid="checklist-remind-apple"]')!.click();
    });
    await flushUi();

    expect(mockAuth.signInWithApple).toHaveBeenCalledTimes(1);
    expect(patchCalls).toEqual([{ oddly_fun: true }]);
    expect(container!.querySelector('[data-testid="checklist-reminder-confirmed"]')?.textContent).toBe(
      "One email a day from pureluck@bainluck.com.",
    );
    expect(container!.querySelector('[data-testid="checklist-remind-off"]')).not.toBeNull();
  });

  it("cancelled sign-in leaves honest off state and shows retry message without sending PATCH", async () => {
    mockAuth.signInWithGoogle.mockImplementationOnce(async () => {
      throw new DOMException("Popup closed", "AbortError");
    });
    await renderResultsAndOpenChecklist(true);

    await act(async () => {
      container!.querySelector<HTMLButtonElement>('[data-testid="checklist-remind-google"]')!.click();
    });
    await flushUi();

    expect(patchCalls).toHaveLength(0);
    expect(container!.querySelector('[data-testid="checklist-reminder-confirmed"]')).toBeNull();
    expect(container!.querySelector('[data-testid="checklist-reminder-error"]')?.textContent).toBe(
      "Sign-in was cancelled. Try again when ready.",
    );
    expect(container!.querySelector('[data-testid="checklist-remind-google"]')).not.toBeNull();
  });

  it("failed PATCH shows error and keeps Remind me tomorrow active for retry, never showing confirmed", async () => {
    mockAuth = makeAuth(true);
    failNextPatch = true;
    await renderResultsAndOpenChecklist(true);

    await act(async () => {
      container!.querySelector<HTMLButtonElement>('[data-testid="checklist-remind-on"]')!.click();
    });
    await flushUi();

    expect(patchCalls).toEqual([{ oddly_fun: true }]);
    expect(container!.querySelector('[data-testid="checklist-reminder-confirmed"]')).toBeNull();
    expect(container!.querySelector('[data-testid="checklist-reminder-error"]')?.textContent).toBe(
      "Could not save that right now. Try again.",
    );
    expect(container!.querySelector('[data-testid="checklist-remind-on"]')).not.toBeNull();
  });

  it("double-tap sends only one opt-in PATCH, reload keeps confirmed state, and Turn off persists off across reload", async () => {
    mockAuth = makeAuth(true);
    await renderResultsAndOpenChecklist(true);

    const btn = container!.querySelector<HTMLButtonElement>('[data-testid="checklist-remind-on"]')!;
    await act(async () => {
      btn.click();
      btn.click();
    });
    await flushUi();

    expect(patchCalls).toEqual([{ oddly_fun: true }]);
    expect(container!.querySelector('[data-testid="checklist-reminder-confirmed"]')).not.toBeNull();

    // Reload while signed in restores confirmed state from GET /api/me/preferences
    await act(async () => {
      root!.unmount();
    });
    container!.remove();
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    await act(async () => {
      root!.render(<ChanceGame pack={SAMPLE_PACK} isLegacyPack={false} isToday={true} showDailyEmailReminder={true} />);
    });
    await flushUi();

    expect(container!.querySelector('[data-testid="checklist-reminder-confirmed"]')?.textContent).toBe(
      "One email a day from pureluck@bainluck.com.",
    );

    // Click Turn off -> sends { oddly_fun: false } and stays off after reload
    await act(async () => {
      container!.querySelector<HTMLButtonElement>('[data-testid="checklist-remind-off"]')!.click();
    });
    await flushUi();

    expect(patchCalls).toEqual([{ oddly_fun: true }, { oddly_fun: false }]);
    expect(container!.querySelector('[data-testid="checklist-remind-on"]')).not.toBeNull();
    expect(container!.querySelector('[data-testid="checklist-reminder-confirmed"]')).toBeNull();

    await act(async () => {
      root!.unmount();
    });
    container!.remove();
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    await act(async () => {
      root!.render(<ChanceGame pack={SAMPLE_PACK} isLegacyPack={false} isToday={true} showDailyEmailReminder={true} />);
    });
    await flushUi();

    expect(container!.querySelector('[data-testid="checklist-remind-on"]')).not.toBeNull();
    expect(container!.querySelector('[data-testid="checklist-reminder-confirmed"]')).toBeNull();
  });

  it("refuses to confirm opt-in when PATCH returns no_changes or updated without oddly_fun: true", async () => {
    mockAuth = makeAuth(true);
    await renderResultsAndOpenChecklist(true);

    nextPatchBodyOverride = { status: "no_changes" };
    await act(async () => {
      container!.querySelector<HTMLButtonElement>('[data-testid="checklist-remind-on"]')!.click();
    });
    await flushUi();

    expect(container!.querySelector('[data-testid="checklist-reminder-confirmed"]')).toBeNull();
    expect(container!.querySelector('[data-testid="checklist-reminder-error"]')?.textContent).toBe(
      "Could not save that right now. Try again.",
    );
    expect(container!.querySelector('[data-testid="checklist-remind-on"]')).not.toBeNull();

    nextPatchBodyOverride = { status: "updated", email_preferences: { marketing: true } };
    await act(async () => {
      container!.querySelector<HTMLButtonElement>('[data-testid="checklist-remind-on"]')!.click();
    });
    await flushUi();

    expect(container!.querySelector('[data-testid="checklist-reminder-confirmed"]')).toBeNull();
    expect(container!.querySelector('[data-testid="checklist-reminder-error"]')?.textContent).toBe(
      "Could not save that right now. Try again.",
    );
    expect(container!.querySelector('[data-testid="checklist-remind-on"]')).not.toBeNull();
  });

  it("keeps confirmed state on turn-off unless PATCH returns oddly_fun: false, then turns off", async () => {
    mockAuth = makeAuth(true);
    serverOddlyFun = true;
    await renderResultsAndOpenChecklist(true);

    expect(container!.querySelector('[data-testid="checklist-reminder-confirmed"]')).not.toBeNull();

    nextPatchBodyOverride = { status: "no_changes" };
    await act(async () => {
      container!.querySelector<HTMLButtonElement>('[data-testid="checklist-remind-off"]')!.click();
    });
    await flushUi();

    expect(container!.querySelector('[data-testid="checklist-reminder-confirmed"]')).not.toBeNull();
    expect(container!.querySelector('[data-testid="checklist-reminder-error"]')?.textContent).toBe(
      "Could not save that right now. Try again.",
    );

    nextPatchBodyOverride = { status: "updated", email_preferences: { oddly_fun: false } };
    await act(async () => {
      container!.querySelector<HTMLButtonElement>('[data-testid="checklist-remind-off"]')!.click();
    });
    await flushUi();

    expect(container!.querySelector('[data-testid="checklist-reminder-confirmed"]')).toBeNull();
    expect(container!.querySelector('[data-testid="checklist-remind-on"]')).not.toBeNull();
  });

  it("Ruling 738: B — adds exact daily-email row in /privacy 'If you sign in' list when release switch is on", async () => {
    let SwitchedOnPrivacyPage: typeof PrivacyPage = PrivacyPage;
    jest.isolateModules(() => {
      jest.doMock("@/hooks", () => ({
        __esModule: true,
        usePageTracking: () => undefined,
        useScrollDepth: () => undefined,
        useEngagementTime: () => undefined,
      }));
      jest.doMock("@/app/guess/BackTomorrowChecklist", () => ({
        __esModule: true,
        SHOW_WEBSITE_DAILY_EMAIL_REMINDER: true,
      }));
      // eslint-disable-next-line @typescript-eslint/no-var-requires
      SwitchedOnPrivacyPage = require("@/app/privacy/page").default as typeof PrivacyPage;
    });
    await act(async () => {
      root!.render(<SwitchedOnPrivacyPage />);
    });
    const signInHeading = Array.from(container!.querySelectorAll("h2")).find(
      (el) => el.textContent === "If you sign in",
    );
    expect(signInHeading).toBeDefined();
    const listItems = Array.from(signInHeading!.parentElement!.querySelectorAll("ul > li"));
    const matchingRow = listItems.find((li) =>
      li.textContent?.includes("The daily email, if you ask for it,"),
    );
    expect(matchingRow).toBeDefined();
    expect(matchingRow!.querySelector("strong")?.textContent).toBe(
      "The daily email, if you ask for it,",
    );
    expect(matchingRow!.textContent?.replace(/\s+/g, " ").trim()).toBe(
      "The daily email, if you ask for it, and what you open and tap in it.",
    );
  });
});
