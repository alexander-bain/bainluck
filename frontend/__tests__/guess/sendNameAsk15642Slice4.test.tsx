/** @jest-environment jsdom */

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

const mockTrackEvent = jest.fn();

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: (...args: unknown[]) => mockTrackEvent(...args),
}));

type MockAuthUser = {
  uid: string;
  email: string | null;
  displayName: string | null;
};

let mockAuthState: {
  user: MockAuthUser | null;
  isLoading: boolean;
  isAuthenticated: boolean;
  isAuthAvailable: boolean;
  authError: string | null;
  signInWithGoogle: jest.Mock;
  signInWithApple: jest.Mock;
  signOut: jest.Mock;
  getToken: jest.Mock;
} = {
  user: null,
  isLoading: false,
  isAuthenticated: false,
  isAuthAvailable: true,
  authError: null,
  signInWithGoogle: jest.fn(),
  signInWithApple: jest.fn(),
  signOut: jest.fn(),
  getToken: jest.fn(async () => null),
};

jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useAuthContext: () => mockAuthState,
  useOptionalAuthContext: () => mockAuthState,
}));

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), prefetch: jest.fn() }),
  usePathname: () => "/guess",
  useSearchParams: () => new URLSearchParams(),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import { sanitizeEvent } from "@/lib/analytics/sanitize";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import {
  hasAnsweredSendNameAsk,
  loadLastPlayerName,
  saveBetCheckAnswer,
  saveGame,
} from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

// On a loaded hosted machine these tests need longer than jest's own 5 seconds (#14722).
jest.setTimeout(30_000);

function makeInventedPack(): GamePack {
  return {
    ...GUESS_PACK,
    id: "2024-01-15",
    code: "s4a",
    cards: GUESS_PACK.cards.map((c, idx) => ({
      ...c,
      id: `fictional-s4-${idx + 1}`,
      prompt: `Invented question ${idx + 1}?`,
      short: `Invented ${idx + 1}`,
      context: `Invented context ${idx + 1}.`,
    })),
  };
}

function mockJsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
    text: async () => JSON.stringify(body),
  } as Response;
}

async function flushUi(rounds = 6) {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await new Promise((r) => setTimeout(r, 15));
    });
  }
}

function setInputValue(el: HTMLInputElement, next: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
  setter?.call(el, next);
  el.dispatchEvent(new Event("input", { bubbles: true }));
}

describe("#15642 Slice 4 + Call 312 item 2 — Name asked once at Send", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;
  let boardNickname = "Player 4821";
  let savedRow: Record<string, unknown> | null = null;
  let patchBodies: Array<Record<string, unknown>> = [];
  let nativeShare: jest.Mock;

  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    window.history.replaceState({}, "", "/guess");
    mockTrackEvent.mockClear();
    boardNickname = "Player 4821";
    savedRow = null;
    patchBodies = [];
    (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;
    saveBetCheckAnswer("no");

    mockAuthState = {
      user: null,
      isLoading: false,
      isAuthenticated: false,
      isAuthAvailable: true,
      authError: null,
      signInWithGoogle: jest.fn(),
      signInWithApple: jest.fn(),
      signOut: jest.fn(),
      getToken: jest.fn(async () => null),
    };

    nativeShare = jest.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "share", { configurable: true, value: nativeShare });

    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      const body = typeof init?.body === "string" ? (JSON.parse(init.body) as Record<string, unknown>) : null;
      if (url.includes("/api/guess/groups/") && url.endsWith("/entries") && method === "POST") {
        boardNickname = String(body?.nickname ?? "Player 4821");
        savedRow = {
          day: "2024-01-15",
          entry_id: 201,
          nickname: boardNickname,
          answers: Array.isArray(body?.answers) ? body.answers : [],
          step_times: Array.isArray(body?.step_times) ? body.step_times : [10, 10, 10],
          points: 225,
          step_points: [75, 75, 75],
          total_time_seconds: 30,
        };
        return mockJsonResponse(201, {
          day: "2024-01-15",
          edition_code: "s4a",
          group_code: "grp12345",
          entry_id: 201,
          entry_key: "key-201",
          entries: [savedRow],
        });
      }
      if (url.includes("/entries/201") && method === "PATCH") {
        if (body) patchBodies.push(body);
        boardNickname = String(body?.nickname ?? boardNickname);
        if (savedRow) savedRow = { ...savedRow, nickname: boardNickname };
        return mockJsonResponse(200, {
          day: "2024-01-15",
          edition_code: "s4a",
          group_code: "grp12345",
          entry_id: 201,
          entry_key: "key-201",
          entries: savedRow ? [savedRow] : [],
        });
      }
      if (url.includes("/api/guess/groups/") && method === "GET") {
        return mockJsonResponse(200, {
          day: "2024-01-15",
          edition_code: "s4a",
          group_code: "grp12345",
          entries: savedRow ? [savedRow] : [],
        });
      }
      if (url.includes("/api/guess/day/") && url.includes("/board")) {
        return mockJsonResponse(200, {
          day: "2024-01-15",
          entry_count: 1,
          players: [],
          score_curve: [],
        });
      }
      return mockJsonResponse(200, { ok: true });
    }) as typeof fetch;

    host = document.createElement("div");
    document.body.appendChild(host);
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

  it("asks What should we call you? at Send for an unnamed player, saves typed name, renames board, and sends updated link", async () => {
    const pack = makeInventedPack();
    const me = emptyEntry(pack, "You", "here");
    me.guesses = pack.cards.map((c) => fullGuess(c));
    saveGame({
      packId: pack.id,
      phase: "results",
      index: pack.cards.length - 1,
      turn: 0,
      here: [me],
      link: [],
    });

    await act(async () => {
      root = createRoot(host);
      root.render(<ChanceGame pack={pack} initialGroupCode={null} isLegacyPack={false} isToday={true} />);
    });
    await flushUi(8);

    expect(host.querySelector('[data-testid="send-name-ask"]')).toBeNull();
    const all15Btn = host.querySelector('[data-testid="share-mode-all15"]') as HTMLButtonElement | null;
    if (all15Btn) await act(async () => { all15Btn.click(); });
    const shareBtn = host.querySelector('[data-testid="share-panel-share"]') as HTMLButtonElement;
    await act(async () => {
      shareBtn.click();
    });
    await flushUi();

    // Opens the ask instead of calling navigator.share immediately with stand-in name
    expect(nativeShare).not.toHaveBeenCalled();
    const ask = host.querySelector('[data-testid="send-name-ask"]') as HTMLElement;
    expect(ask).not.toBeNull();
    expect(ask.textContent).toContain("What should we call you?");
    expect(ask.textContent).not.toMatch(/\b(bet|bets|betting|wager|wagers|sportsbook|bookmaker|oddsmaker|odds)\b/i);
    expect(ask.textContent).not.toMatch(/[\u2014\u2013]|--/);

    const input = host.querySelector('[data-testid="send-name-input"]') as HTMLInputElement;
    const saveBtn = host.querySelector('[data-testid="send-name-save"]') as HTMLButtonElement;
    expect(input.value).toBe("");
    expect(saveBtn.disabled).toBe(true);

    await act(async () => {
      setInputValue(input, "Maya");
    });
    expect(saveBtn.disabled).toBe(false);

    await act(async () => {
      saveBtn.click();
    });
    await flushUi(8);

    expect(host.querySelector('[data-testid="send-name-ask"]')).toBeNull();
    expect(loadLastPlayerName()).toBe("Maya");
    expect(hasAnsweredSendNameAsk()).toBe(true);
    expect(patchBodies).toEqual([{ entry_key: "key-201", nickname: "Maya" }]);
    expect(nativeShare).toHaveBeenCalledTimes(1);
    const sharedUrl = new URL(nativeShare.mock.calls[0][0].url);
    expect(sharedUrl.searchParams.get("n")).toBe("Maya");
    expect(mockTrackEvent).toHaveBeenCalledWith(
      "guess_results_tap",
      expect.objectContaining({
        guess_day: "2024-01-15",
        tap_target: "send_name_save",
      }),
    );

    const sanitized = sanitizeEvent("guess_results_tap", {
      guess_day: "2024-01-15",
      tap_target: "send_name_save",
      has_group: true,
      is_legacy_pack: false,
    });
    expect(sanitized?.params.tap_target).toBe("send_name_save");
  });

  it("Call 186 + Call 312 item 2: signed-in player keeps given name unread until tap, then prefills inside ask with Skip option", async () => {
    mockAuthState = {
      ...mockAuthState,
      isAuthenticated: true,
      user: { uid: "u-jordan", email: "jordan@example.com", displayName: "Jordan Lee" },
      getToken: jest.fn(async () => "tok-jordan"),
    };

    const pack = makeInventedPack();
    const me = emptyEntry(pack, "You", "here");
    me.guesses = pack.cards.map((c) => fullGuess(c));
    saveGame({
      packId: pack.id,
      phase: "results",
      index: pack.cards.length - 1,
      turn: 0,
      here: [me],
      link: [],
    });

    await act(async () => {
      root = createRoot(host);
      root.render(<ChanceGame pack={pack} initialGroupCode={null} isLegacyPack={false} isToday={true} />);
    });
    await flushUi(8);

    // Before tapping Send, Call 186 holds: displayName is NEVER saved or placed in the board/link.
    expect(loadLastPlayerName()).toBe("");
    expect(patchBodies).toEqual([]);

    const all15Btn = host.querySelector('[data-testid="share-mode-all15"]') as HTMLButtonElement | null;
    if (all15Btn) await act(async () => { all15Btn.click(); });
    await act(async () => {
      (host.querySelector('[data-testid="share-panel-share"]') as HTMLButtonElement).click();
    });
    await flushUi();

    // Input inside the ask is prefilled with first name so one tap keeps it, and Skip never saves it.
    const input = host.querySelector('[data-testid="send-name-input"]') as HTMLInputElement;
    expect(input.value).toBe("Jordan");
    const saveBtn = host.querySelector('[data-testid="send-name-save"]') as HTMLButtonElement;
    expect(saveBtn.disabled).toBe(false);

    // If skipped, Jordan is NOT saved or patched, ask is remembered as answered once, and subsequent Send goes straight to share.
    await act(async () => {
      (host.querySelector('[data-testid="send-name-skip"]') as HTMLButtonElement).click();
    });
    await flushUi(6);

    expect(loadLastPlayerName()).toBe("");
    expect(patchBodies).toEqual([]);
    expect(hasAnsweredSendNameAsk()).toBe(true);
    expect(nativeShare).toHaveBeenCalledTimes(1);
    expect(mockTrackEvent).toHaveBeenCalledWith(
      "guess_results_tap",
      expect.objectContaining({
        guess_day: "2024-01-15",
        tap_target: "send_name_skip",
      }),
    );

    // Second tap goes directly to navigator.share without re-asking.
    await act(async () => {
      (host.querySelector('[data-testid="share-panel-share"]') as HTMLButtonElement).click();
    });
    await flushUi();
    expect(host.querySelector('[data-testid="send-name-ask"]')).toBeNull();
    expect(nativeShare).toHaveBeenCalledTimes(2);
  });

  it("Checker #15642: disables Save and send on disallowed chars (#) and keeps prompt open without local save or share on server refusal", async () => {
    const pack = makeInventedPack();
    const me = emptyEntry(pack, "You", "here");
    me.guesses = pack.cards.map((c) => fullGuess(c));
    saveGame({
      packId: pack.id,
      phase: "results",
      index: pack.cards.length - 1,
      turn: 0,
      here: [me],
      link: [],
    });

    const baseFetch = global.fetch;
    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.includes("/api/guess/groups/") && method === "PATCH") {
        return mockJsonResponse(422, { detail: "Please choose another name for the group board." });
      }
      return (baseFetch as typeof fetch)(input, init);
    }) as typeof fetch;

    await act(async () => {
      root = createRoot(host);
      root.render(<ChanceGame pack={pack} initialGroupCode={null} isLegacyPack={false} isToday={true} />);
    });
    await flushUi(8);

    const all15Btn = host.querySelector('[data-testid="share-mode-all15"]') as HTMLButtonElement | null;
    if (all15Btn) await act(async () => { all15Btn.click(); });
    await act(async () => {
      (host.querySelector('[data-testid="share-panel-share"]') as HTMLButtonElement).click();
    });
    await flushUi();

    const input = host.querySelector('[data-testid="send-name-input"]') as HTMLInputElement;
    const saveBtn = host.querySelector('[data-testid="send-name-save"]') as HTMLButtonElement;

    // Invalid character "#" warns and disables Save and send; Enter does not share or save.
    await act(async () => {
      setInputValue(input, "Maya#");
    });
    expect(saveBtn.disabled).toBe(true);
    expect(host.querySelector('[data-testid="send-name-error"]')?.textContent).toContain("Letters, numbers");
    await act(async () => {
      input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    });
    await flushUi(4);
    expect(nativeShare).not.toHaveBeenCalled();
    expect(loadLastPlayerName()).toBe("");
    expect(host.querySelector('[data-testid="send-name-ask"]')).not.toBeNull();

    // Even when a valid-char name hits a 422 server refusal, prompt stays open without local save or share.
    await act(async () => {
      setInputValue(input, "Maya");
    });
    expect(saveBtn.disabled).toBe(false);
    await act(async () => {
      saveBtn.click();
    });
    await flushUi(6);
    expect(nativeShare).not.toHaveBeenCalled();
    expect(loadLastPlayerName()).toBe("");
    expect(hasAnsweredSendNameAsk()).toBe(false);
    expect(host.querySelector('[data-testid="send-name-ask"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="send-name-error"]')?.textContent).toContain("Could not update your name right now.");
  });

  it("#15973 follow-up: pressing Enter in send-name-input while a save is running shows the same Saving… busy state as the button", async () => {
    const pack = makeInventedPack();
    const me = emptyEntry(pack, "You", "here");
    me.guesses = pack.cards.map((c) => fullGuess(c));
    saveGame({
      packId: pack.id,
      phase: "results",
      index: pack.cards.length - 1,
      turn: 0,
      here: [me],
      link: [],
    });

    let patchCalls = 0;
    let resolvePatch!: (res: Response) => void;
    const baseFetch = global.fetch;
    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.includes("/api/guess/groups/") && method === "PATCH") {
        patchCalls += 1;
        return new Promise<Response>((resolve) => {
          resolvePatch = resolve;
        });
      }
      return (baseFetch as typeof fetch)(input, init);
    }) as typeof fetch;

    await act(async () => {
      root = createRoot(host);
      root.render(<ChanceGame pack={pack} initialGroupCode={null} isLegacyPack={false} isToday={true} />);
    });
    await flushUi(8);

    const all15Btn = host.querySelector('[data-testid="share-mode-all15"]') as HTMLButtonElement | null;
    if (all15Btn) await act(async () => { all15Btn.click(); });
    await act(async () => {
      (host.querySelector('[data-testid="share-panel-share"]') as HTMLButtonElement).click();
    });
    await flushUi();

    const input = host.querySelector('[data-testid="send-name-input"]') as HTMLInputElement;
    const saveBtn = host.querySelector('[data-testid="send-name-save"]') as HTMLButtonElement;
    await act(async () => {
      setInputValue(input, "Maya");
    });
    expect(saveBtn.disabled).toBe(false);

    // Start the save without resolving the PATCH yet.
    await act(async () => {
      saveBtn.click();
    });
    await flushUi(2);

    expect(patchCalls).toBe(1);
    expect(saveBtn.disabled).toBe(true);
    expect(saveBtn.textContent).toBe("Saving…");

    // Pressing Enter while the save is in flight must not double-PATCH or share,
    // and must show the same Saving… busy indicator.
    await act(async () => {
      input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    });
    await flushUi(2);

    expect(patchCalls).toBe(1);
    expect(nativeShare).not.toHaveBeenCalled();
    const busyEl = host.querySelector('[data-testid="send-name-busy"]');
    expect(busyEl).not.toBeNull();
    expect(busyEl?.getAttribute("role")).toBe("status");
    expect(busyEl?.textContent).toBe("Saving…");

    await act(async () => {
      resolvePatch(
        mockJsonResponse(200, {
          day: "2024-01-15",
          edition_code: "p145",
          group_code: "grp12345ab",
          entries: [
            {
              entry_id: 201,
              nickname: "Maya",
              answers: pack.cards.map((c) => fullGuess(c)),
              step_times: pack.steps.map(() => 8),
              points: 700,
              step_points: pack.steps.map(() => 230),
              total_time_seconds: 24,
            },
          ],
        }),
      );
    });
    await flushUi(8);

    expect(patchCalls).toBe(1);
    expect(nativeShare).toHaveBeenCalledTimes(1);
    expect(host.querySelector('[data-testid="send-name-ask"]')).toBeNull();
  });
});
