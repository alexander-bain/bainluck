/**
 * @jest-environment jsdom
 */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), back: jest.fn(), refresh: jest.fn() }),
  usePathname: () => "/guess",
  useSearchParams: () => new URLSearchParams(),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => ({
    user: null,
    isAuthenticated: false,
    loading: false,
    signOut: jest.fn(),
  }),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import { GUESS_PACK } from "@/lib/guess/pack";
import { loadGame, loadLastPlayerName, saveBetCheckAnswer } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function makePastPack(id = "2024-11-15"): GamePack {
  return {
    ...GUESS_PACK,
    id,
    code: "p145",
    cards: GUESS_PACK.cards.slice(0, 2),
    steps: GUESS_PACK.steps.slice(0, 2),
  };
}

function setInputValue(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
  setter?.call(input, value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

async function flushUi(rounds = 10) {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

describe("#15642 website remaining refused-name paths", () => {
  const origFetch = globalThis.fetch;
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    jest.useFakeTimers({ now: new Date("2026-12-04T20:00:00Z") });
    localStorage.clear();
    saveBetCheckAnswer("no");
    window.history.replaceState({}, "", "/guess");
    window.scrollTo = jest.fn();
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
    globalThis.fetch = origFetch;
    jest.useRealTimers();
    jest.restoreAllMocks();
  });

  it.each([
    { label: "422 nickname_refused -> 422 nickname_refused", status: 422, retryStatus: 422, body: { detail: "Pick another name.", reason: "nickname_refused" }, retryBody: { detail: "Pick another name.", reason: "nickname_refused" } },
    { label: "409 already on board -> 409 already on board", status: 409, retryStatus: 409, body: { detail: "That name is already on this board." }, retryBody: { detail: "That name is already on this board." } },
    { label: "409 already on board -> unrelated 422", status: 409, retryStatus: 422, body: { detail: "That name is already on this board." }, retryBody: { detail: "Field formatting error", reason: "validation_error" } },
  ])(
    "clears refused names, never resends on reload, and preserves finished game ($label)",
    async ({ status, retryStatus, body, retryBody }) => {
      const pack = makePastPack();
      const postNicknames: string[] = [];
      let acceptSam = false;

      globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        const method = (init?.method ?? "GET").toUpperCase();

        if (url.includes("/api/guess/board")) {
          return {
            ok: true,
            status: 200,
            json: async () => ({
              day: pack.id,
              total: 0,
              page: 1,
              page_size: 20,
              has_more: false,
              entries: [],
            }),
          } as Response;
        }
        if (url.includes("/api/guess/groups/INV123/entries") && method === "POST") {
          const parsed = JSON.parse(String(init?.body ?? "{}")) as { nickname: string };
          postNicknames.push(parsed.nickname);
          if (acceptSam && parsed.nickname === "Sam") {
            return {
              ok: true,
              status: 201,
              json: async () => ({
                code: "INV123",
                day: pack.id,
                entry_id: 777,
                entry_key: "key-777",
                entries: [
                  {
                    id: 777,
                    nickname: "Sam",
                    source: "here",
                    answers: [50, 50],
                    step_times: [1, 1],
                  },
                ],
              }),
            } as Response;
          }
          const isRetryAttempt = postNicknames.length >= 2;
          return {
            ok: false,
            status: isRetryAttempt ? retryStatus : status,
            json: async () => (isRetryAttempt ? retryBody : body),
          } as Response;
        }
        if (url.includes("/api/guess/groups/INV123")) {
          return {
            ok: true,
            status: 200,
            json: async () => ({
              code: "INV123",
              day: pack.id,
              entries: [
                {
                  id: 101,
                  nickname: "Maya",
                  source: "here",
                  answers: [40, 60],
                  step_times: [2, 2],
                },
              ],
            }),
          } as Response;
        }
        return { ok: true, status: 200, json: async () => ({}) } as Response;
      }) as unknown as typeof fetch;

      window.history.replaceState({}, "", "/guess?g=INV123");
      root = createRoot(host);
      await act(async () => {
        root!.render(<ChanceGame pack={pack} initialGroupCode="INV123" isLegacyPack={false} isToday={true} />);
      });
      await flushUi();

      const nameInput = host.querySelector('[data-testid="name-input"]') as HTMLInputElement;
      await act(async () => {
        setInputValue(nameInput, "Jordan");
      });
      await act(async () => {
        (host.querySelector('[data-testid="start-button"]') as HTMLButtonElement).click();
      });
      await flushUi();

      for (let i = 0; i < pack.cards.length; i += 1) {
        const tapZero = host.querySelector('[data-testid="tap-0"]') as HTMLButtonElement | null;
        if (tapZero) {
          await act(async () => {
            tapZero.click();
          });
        }
        const lockBtn = host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement;
        await act(async () => {
          lockBtn.click();
        });
        await flushUi(4);
        const nextBtn = host.querySelector('[data-testid="next-button"]') as HTMLButtonElement;
        await act(async () => {
          nextBtn.click();
        });
        await flushUi(8);
      }

      // Initial submit for "Jordan" failed with conflict -> immediately cleared from remembered & saved game
      expect(postNicknames).toEqual(["Jordan"]);
      expect(loadLastPlayerName()).toBe("");
      expect(loadGame(pack)?.here[0]?.name).toBe("You");

      const conflictInput = host.querySelector('[data-testid="conflict-name-input"]') as HTMLInputElement;
      const conflictSaveBtn = host.querySelector('[data-testid="conflict-save-button"]') as HTMLButtonElement;
      expect(conflictInput).not.toBeNull();
      expect(conflictSaveBtn).not.toBeNull();

      await act(async () => {
        setInputValue(conflictInput, "Devon");
      });
      await act(async () => {
        conflictSaveBtn.click();
      });
      await flushUi();

      // Refused original "Jordan" and refused replacement "Devon" must NOT persist in remembered-name or saved game
      expect(postNicknames).toEqual(["Jordan", "Devon"]);
      expect(loadLastPlayerName()).toBe("");
      const savedAfterRefusal = loadGame(pack);
      expect(savedAfterRefusal?.here[0]?.name).toBe("You");
      expect(savedAfterRefusal?.here[0]?.guesses).toHaveLength(pack.cards.length);
      expect(savedAfterRefusal?.refusedBoardName?.groupCode).toBe("INV123");

      // Simulate browser reload -> must NOT resend Jordan or Devon without a tap, and must ask for a new name
      await act(async () => {
        root!.unmount();
      });
      postNicknames.length = 0;
      root = createRoot(host);
      await act(async () => {
        root!.render(<ChanceGame pack={pack} initialGroupCode="INV123" isLegacyPack={false} isToday={true} />);
      });
      await flushUi();

      expect(postNicknames).toEqual([]);
      expect(host.textContent).not.toContain("Jordan");
      expect(host.textContent).not.toContain("Devon");

      // Submitting an accepted replacement ("Sam") now persists cleanly
      acceptSam = true;
      const conflictInputReloaded = host.querySelector('[data-testid="conflict-name-input"]') as HTMLInputElement;
      const conflictSaveReloaded = host.querySelector('[data-testid="conflict-save-button"]') as HTMLButtonElement;
      await act(async () => {
        setInputValue(conflictInputReloaded, "Sam");
      });
      await act(async () => {
        conflictSaveReloaded.click();
      });
      await flushUi();

      expect(postNicknames).toEqual(["Sam"]);
      expect(loadLastPlayerName()).toBe("Sam");
      const savedAfterAccept = loadGame(pack);
      expect(savedAfterAccept?.here[0]?.name).toBe("Sam");
      expect(savedAfterAccept?.refusedBoardName).toBeUndefined();
      expect(host.querySelector('[data-testid="conflict-name-input"]')).toBeNull();

      // Subsequent reload keeps Sam cleanly without resubmitting
      await act(async () => {
        root!.unmount();
      });
      postNicknames.length = 0;
      root = createRoot(host);
      await act(async () => {
        root!.render(<ChanceGame pack={pack} initialGroupCode="INV123" isLegacyPack={false} isToday={true} />);
      });
      await flushUi();
      expect(postNicknames).toEqual([]);
    },
  );

  it("disables Start when a second player draft has disallowed characters even after a valid first player was added", async () => {
    const pack = makePastPack();
    globalThis.fetch = jest.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => ({ day: pack.id, total: 0, page: 1, page_size: 20, has_more: false, entries: [] }),
    })) as unknown as typeof fetch;

    root = createRoot(host);
    await act(async () => {
      root!.render(<ChanceGame pack={pack} initialGroupCode={null} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();

    const nameInput = host.querySelector('[data-testid="name-input"]') as HTMLInputElement;
    const addBtn = host.querySelector('[data-testid="add-name-button"]') as HTMLButtonElement;

    await act(async () => {
      setInputValue(nameInput, "Maya");
    });
    await act(async () => {
      addBtn.click();
    });
    await flushUi();

    let startBtn = host.querySelector('[data-testid="start-button"]') as HTMLButtonElement;
    expect(startBtn.disabled).toBe(false);

    // Invalid character in second draft disables Add AND disables Start
    await act(async () => {
      setInputValue(nameInput, "Devon!");
    });
    await flushUi();

    expect(addBtn.disabled).toBe(true);
    expect(host.querySelector('[data-testid="name-char-hint"]')).not.toBeNull();
    startBtn = host.querySelector('[data-testid="start-button"]') as HTMLButtonElement;
    expect(startBtn.disabled).toBe(true);

    // Even forced click leaves us on the home screen and saves no "Devon!"
    await act(async () => {
      startBtn.click();
    });
    await flushUi();
    expect(host.querySelector('[data-testid="start-button"]')).not.toBeNull();
    expect(loadGame(pack)).toBeNull();

    // Clearing the invalid draft re-enables Start for Maya alone
    await act(async () => {
      setInputValue(nameInput, "");
    });
    await flushUi();
    startBtn = host.querySelector('[data-testid="start-button"]') as HTMLButtonElement;
    expect(startBtn.disabled).toBe(false);
  });
});
