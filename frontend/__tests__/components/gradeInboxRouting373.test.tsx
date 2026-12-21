/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

let mockSearchString = "";

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), back: jest.fn() }),
  usePathname: () => "/grade",
  useSearchParams: () => new URLSearchParams(mockSearchString),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

let mockAuthState: {
  secret: string;
  mode: "secret" | "account";
  email: string | null;
  displayName: string | null;
  accessLevel: "reader" | "labeler" | "admin" | "owner" | null;
  clearSecret: jest.Mock;
} = {
  secret: "tok-labeler",
  mode: "account",
  email: "helper@example.com",
  displayName: "Maya",
  accessLevel: "labeler",
  clearSecret: jest.fn(),
};

let mockAuthContextUser: { uid: string; email: string } | null = null;

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) =>
    React.createElement(React.Fragment, null, children),
  useAdminAuth: () => mockAuthState,
}));

jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useOptionalAuthContext: () =>
    mockAuthContextUser ? { user: mockAuthContextUser } : null,
}));

import GradePage from "@/app/grade/page";
import UnifiedLabelPage from "@/app/grade/label/page";

async function flushEffects() {
  for (let i = 0; i < 6; i++) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

describe("Call 371 item 2 & Call 373 item 2 (#14562) — one inbox at /grade", () => {
  beforeAll(() => {
    jest.useFakeTimers();
    jest.setSystemTime(new Date("2026-12-14T20:00:00Z"));
    (globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
    window.scrollTo = jest.fn();
  });

  afterAll(() => {
    jest.useRealTimers();
  });

  beforeEach(() => {
    window.localStorage.clear();
    jest.restoreAllMocks();
    window.history.replaceState(null, "", "/grade");
    mockAuthContextUser = null;
    mockSearchString = "";
  });

  test("/grade opens the inbox with Waiting for you before Finished, N left badges, no footer links, and /grade?morning=1 opens Who's grading?", async () => {
    mockAuthState = {
      secret: "tok-labeler",
      mode: "account",
      email: "helper@example.com",
      displayName: "Maya",
      accessLevel: "labeler",
      clearSecret: jest.fn(),
    };
    const requestedUrls: string[] = [];
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      requestedUrls.push(url);
      if (url.includes("/api/admin/ranking/label/batches")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            grader: "Maya",
            batches: [
              {
                batch_id: "done-set",
                surface: "label_claim",
                question_kind: "claim_truth",
                title: "Finished Check Set",
                short_label: "Already done set",
                intro: "Check claims.",
                example_count: 5,
                total_items: 12,
                completed_count: 12,
              },
              {
                batch_id: "open-set",
                surface: "label_triage",
                question_kind: "keep_fix_drop",
                title: "Active Card Check",
                short_label: "Keep, fix, dull, or drop",
                intro: "Judge cards.",
                example_count: 5,
                total_items: 25,
                completed_count: 0,
              },
            ],
          }),
        } as Response;
      }
      if (url.includes("/api/admin/ranking/grade-deck")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            switch_on: true,
            slate_id: "2026-12-14",
            surface: "morning_opening",
            captured_at: "2026-12-14T15:15:00Z",
            ranker_version: "v1",
            items: [
              {
                position: 1,
                item_key: "ev-1",
                title: "Meadowlark Owls vs Redwood Stags",
                probability: 0.62,
                card: null,
              },
            ],
          }),
        } as Response;
      }
      return { ok: false, status: 404, json: async () => ({}) } as Response;
    }) as unknown as typeof fetch;

    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    await act(async () => {
      root.render(React.createElement(GradePage));
    });
    await flushEffects();

    const text = container.textContent ?? "";
    expect(text).toContain("Labeling");
    expect(text).not.toContain("Quick Phone Labeling");
    expect(text).toContain("Waiting for you");
    expect(text).not.toContain("Choose a question style");
    expect(text).toContain("Finished");
    expect(text).not.toContain("Owner / gold reviewer");
    expect(text).not.toContain("5 examples · 25 cards");

    const waitingBox = container.querySelector('[data-testid="label-inbox-waiting"]');
    const finishedBox = container.querySelector('[data-testid="label-inbox-finished"]');
    expect(waitingBox?.textContent).toContain("Active Card Check");
    expect(waitingBox?.textContent).toContain("25 left");
    expect(waitingBox?.textContent).not.toContain("Finished Check Set");
    expect(finishedBox?.textContent).toContain("Finished Check Set");
    expect(finishedBox?.textContent).toContain("Done");
    expect(container.querySelector('[href="/grade/pair"]')).toBeNull();
    expect(container.querySelector('[href="/grade/groupings"]')).toBeNull();
    expect(requestedUrls.some((u) => u.includes("/search-eval"))).toBe(false);
    expect(requestedUrls.some((u) => u.includes("/grade-deck"))).toBe(false);

    // Explicit morning link `/grade?morning=1` opens "Who's grading?".
    mockSearchString = "morning=1";
    window.history.replaceState(null, "", "/grade?morning=1");
    await act(async () => {
      root.render(React.createElement(GradePage));
    });
    await flushEffects();
    expect(container.textContent).toContain("Who's grading?");

    await act(async () => {
      root.unmount();
    });
    container.remove();
  });

  test("admin sees waiting extra grading screens and hides done/unready ones; owner also sees Searches; signed-in secret user never sees Owner/gold checkbox", async () => {
    mockAuthState = {
      secret: "tok-admin",
      mode: "account",
      email: "admin@example.com",
      displayName: "Devon",
      accessLevel: "admin",
      clearSecret: jest.fn(),
    };

    const installFetchMock = () => {
      global.fetch = jest.fn(async (input: RequestInfo | URL) => {
        const url = typeof input === "string" ? input : input.toString();
        const jsonRes = (body: unknown, ok = true, status = 200) =>
          ({
            ok,
            status,
            json: async () => body,
            text: async () => JSON.stringify(body),
          }) as unknown as Response;
        if (url.includes("/api/admin/ranking/label/batches")) {
          const linked = ["morning", "pair", "scout", "sets-v2", "size-pairs"];
          if (mockAuthState.accessLevel === "owner") linked.unshift("searches");
          const ids = [...linked, "containers-v2", "game-nuggets"];
          return jsonRes({
            batches: [],
            inbox_order: ids.map((id, i) => ({
              id, place: i + 1, start_here: i === 0, record_only: !linked.includes(id),
            })),
          });
        }
        if (url.includes("/api/admin/ranking/search-eval")) {
          return jsonRes({ total: 100, graded: 20 });
        }
        if (url.includes("/api/admin/ranking/grade-deck")) {
          return jsonRes({
            switch_on: true,
            slate_id: "2026-12-14",
            surface: "morning_opening",
            captured_at: "2026-12-14T15:15:00Z",
            ranker_version: "v1",
            items: [
              { position: 1, item_key: "m1", title: "Card 1", probability: 0.55, card: { type: "event", data: {} } },
              { position: 2, item_key: "m2", title: "Card 2", probability: 0.65, card: { type: "event", data: {} } },
            ],
          });
        }
        if (url.includes("/api/admin/ranking/grades?")) {
          return jsonRes({ tally: [{ grader: "Devon", kid: false, today: 0 }] });
        }
        if (url.includes("/api/admin/ranking/pair-picks")) {
          return jsonRes({ slate_id: "2026-12-14", surface: "morning_pair", picks: [] });
        }
        if (url.includes("/api/admin/ranking/pair")) {
          return jsonRes({
            slate_id: "2026-12-14",
            pair: "p1",
            captured_at: "2026-12-14T15:15:00Z",
            left: [{ card: {} }],
            right: [{ card: {} }],
          });
        }
        if (url.includes("/api/admin/ranking/grouping-deck")) {
          throw new Error("groupings deck should not be probed");
        }
        if (url.includes("/api/containers/preview/kit-pages")) {
          return jsonRes({
            status: "ready",
            deck_id: "kit-v2-test",
            pages: [{ slug: "a", title: "A", kicker: "K", variants: [] }],
          });
        }
        if (url.includes("/api/admin/ranking/game-nuggets/deck")) {
          return jsonRes({
            slate_id: "s1",
            surface: "game_nuggets",
            games_count: 1,
            games: [{ event_id: 1, home_team: "Owls", away_team: "Stags", sport: "nfl", status: "scheduled", commence_time: null, nugget_count: 5, graded_count: 2 }],
            summary: { graded_count: 2, yes_count: 1, no_count: 1, repeat_rate: null, target_rate: 0.1, meets_target: true },
          });
        }
        if (url.includes("/api/admin/ranking/scout-deck")) {
          return jsonRes({
            status: "ready",
            deck_date: "2026-12-14",
            items: [{ item_id: "sc-1" }, { item_id: "sc-2" }],
          });
        }
        if (url.includes("/api/admin/ranking/screens") || url.includes("/api/admin/ranking/screen-grades")) {
          throw new Error("retired screens deck should not be probed");
        }
        if (url.includes("/api/admin/ranking/size-pairs")) {
          return jsonRes({ slate_id: "size-pairs-v1", surface: "size_pairs", pass_threshold: 90, total_pairs: 100, graded_ids: ["1", "2"], pairs: [] });
        }
        if (url.includes("surface=grade_containers_v2")) return jsonRes([]);
        if (url.includes("surface=grade_containers_deck")) {
          throw new Error("retired containers deck should not be probed");
        }
        if (url.includes("surface=grade_forms_deck")) {
          throw new Error("retired forms deck should not be probed");
        }
        if (url.includes("surface=grade_scout_morning_deck")) return jsonRes([]);
        if (url.includes("surface=grade_sets_v2_deck")) return jsonRes([]);
        return jsonRes({}, false, 404);
      }) as unknown as typeof fetch;
    };

    installFetchMock();
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    await act(async () => {
      root.render(React.createElement(UnifiedLabelPage));
    });
    await flushEffects();

    // Waiting admin screens show under Waiting; retired Groupings never appears; record-only sets sit under Record only with Open; Searches (owner-only) hides for admin.
    const waitingEl = container.querySelector('[data-testid="label-inbox-waiting"]');
    const finishedEl = container.querySelector('[data-testid="label-inbox-finished"]');
    const recordOnlyEl = container.querySelector('[data-testid="label-inbox-record-only"]');
    expect(waitingEl?.querySelector('[data-testid="label-inbox-other-morning"]')?.getAttribute("href")).toBe("/grade?morning=1");
    expect(waitingEl?.querySelector('[data-testid="label-inbox-other-morning"]')?.textContent).toContain("2 left");
    expect(waitingEl?.querySelector('[data-testid="label-inbox-other-pair"]')?.getAttribute("href")).toBe("/grade/pair");
    expect(waitingEl?.querySelector('[data-testid="label-inbox-other-groupings"]')).toBeNull();
    expect(finishedEl?.querySelector('[data-testid="label-inbox-other-groupings"]') ?? null).toBeNull();
    expect(container.querySelector('[href="/grade/groupings"]')).toBeNull();
    expect(waitingEl?.querySelector('[data-testid="label-inbox-other-containers-v2"]')).toBeNull();
    expect(finishedEl?.querySelector('[data-testid="label-inbox-other-containers-v2"]') ?? null).toBeNull();
    expect(waitingEl?.querySelector('[data-testid="label-inbox-other-containers"]')).toBeNull();
    expect(waitingEl?.querySelector('[data-testid="label-inbox-other-forms"]')).toBeNull();
    expect(waitingEl?.querySelector('[data-testid="label-inbox-other-game-nuggets"]')).toBeNull();
    expect(waitingEl?.querySelector('[data-testid="label-inbox-other-screens"]')).toBeNull();
    expect(recordOnlyEl?.querySelector('[data-testid="label-inbox-other-containers-v2"]')?.getAttribute("href")).toBe("/grade/containers-v2");
    expect(recordOnlyEl?.querySelector('[data-testid="label-inbox-other-containers-v2"]')?.textContent).toContain("Open");
    expect(recordOnlyEl?.querySelector('[data-testid="label-inbox-other-containers-v2"]')?.textContent).not.toContain("left");
    expect(recordOnlyEl?.querySelector('[data-testid="label-inbox-other-containers"]')).toBeNull();
    expect(recordOnlyEl?.querySelector('[data-testid="label-inbox-other-forms"]')).toBeNull();
    expect(recordOnlyEl?.querySelector('[data-testid="label-inbox-other-game-nuggets"]')?.getAttribute("href")).toBe("/grade/game-nuggets");
    expect(recordOnlyEl?.querySelector('[data-testid="label-inbox-other-game-nuggets"]')?.textContent).toContain("Open");
    expect(recordOnlyEl?.querySelector('[data-testid="label-inbox-other-screens"]')).toBeNull();
    expect(waitingEl?.querySelector('[data-testid="label-inbox-other-scout"]')?.textContent).toContain("2 left");
    expect(waitingEl?.querySelector('[data-testid="label-inbox-other-sets-v2"]')?.textContent).toContain("40 left");
    expect(waitingEl?.querySelector('[data-testid="label-inbox-other-sets-v2"]')?.textContent).toContain("Nov 23, 2026");
    expect(waitingEl?.querySelector('[data-testid="label-inbox-other-size-pairs"]')?.textContent).toContain("98 left");
    expect(waitingEl?.querySelector('[data-testid="label-inbox-other-size-pairs"]')?.textContent).toContain("Nov 30, 2026");
    expect(container.querySelector('[data-testid="label-inbox-searches-row"]')).toBeNull();

    // Switch to owner -> Searches appears too.
    mockAuthState = {
      ...mockAuthState,
      accessLevel: "owner",
    };
    await act(async () => {
      root.render(React.createElement(UnifiedLabelPage));
    });
    await flushEffects();
    expect(container.querySelector('[data-testid="label-inbox-searches-row"]')?.textContent).toContain("80 left");

    // Signed-in site user using admin secret still sees "Owner / gold reviewer" and posts its checked state (only mode === "account" hides it).
    mockAuthContextUser = { uid: "u-signed-in", email: "signed@example.com" };
    mockAuthState = {
      secret: "tok-secret",
      mode: "secret",
      email: null,
      displayName: null,
      accessLevel: null,
      clearSecret: jest.fn(),
    };
    const postedBodies: Array<{ expert?: boolean; grader?: string }> = [];
    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batches")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            grader: null,
            batches: [
              {
                batch_id: "b-secret",
                surface: "label_claim",
                question_kind: "claim_truth",
                title: "Secret Batch",
                short_label: "Short",
                intro: "Intro",
                example_count: 0,
                total_items: 1,
                completed_count: 0,
              },
            ],
          }),
        } as Response;
      }
      if (url.includes("/api/admin/ranking/label/batch/b-secret")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            batch_id: "b-secret",
            surface: "label_claim",
            question_kind: "claim_truth",
            title: "Secret Batch",
            short_label: "Short",
            intro: "Intro",
            instructions: [],
            choices: [{ value: "true", label: "True", hint: "Yes" }],
            examples: [],
            total_items: 1,
            already_completed: 0,
            items: [
              {
                item_key: "k1",
                position: 1,
                kind: "claim_truth",
                prompt: "Check",
                card: {
                  market_id: 1,
                  title: "Meadowlark Owls?",
                  category: "Sports",
                  date_line: "Jan 1, 2025",
                  outcomes: ["Yes", "No"],
                  rules_note: "Rules.",
                  claim_text: "Owls at 50%.",
                  what_to_check: ["Verify."],
                },
              },
            ],
          }),
        } as Response;
      }
      if (url.includes("/api/admin/ranking/label/answers")) {
        postedBodies.push(JSON.parse(String(init?.body || "{}")));
        return { ok: true, status: 200, json: async () => ({ status: "ok" }) } as Response;
      }
      return { ok: true, status: 200, json: async () => ({ batch_id: "b-secret", total_items: 1, done_count: 1, check_performance: { planted_seen: 0, planted_caught: 0, known_clean_seen: 0, false_alarms: 0, known_total: 0, known_exact_matches: 0 }, peer_overlap_items: 0, peer_matched_items: 0, helper_rows_kept_apart: true, grader_expert: true, grader_pool: "expert_gold", expert_labeler_count: 1, helper_labeler_count: 0 }) } as Response;
    }) as unknown as typeof fetch;

    const secretContainer = document.createElement("div");
    document.body.appendChild(secretContainer);
    const secretRoot = createRoot(secretContainer);
    await act(async () => {
      secretRoot.render(React.createElement(UnifiedLabelPage));
    });
    await flushEffects();

    expect(secretContainer.textContent).toContain("Owner / gold reviewer");
    const nameEl = secretContainer.querySelector('input[aria-label="Your name"]') as HTMLInputElement;
    const expertBox = secretContainer.querySelector('input[type="checkbox"]') as HTMLInputElement;
    expect(expertBox).not.toBeNull();
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      setter?.call(nameEl, "Alex");
      nameEl.dispatchEvent(new Event("input", { bubbles: true }));
      expertBox.click();
    });
    const startSecret = Array.from(secretContainer.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Start cards"),
    );
    await act(async () => {
      startSecret?.click();
    });
    await flushEffects();
    const guideStartSecret = Array.from(secretContainer.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Start cards"),
    );
    if (guideStartSecret) {
      await act(async () => {
        guideStartSecret.click();
      });
      await flushEffects();
    }
    const trueBtn = Array.from(secretContainer.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("True"),
    );
    await act(async () => {
      trueBtn?.click();
    });
    await flushEffects();
    expect(postedBodies[0]?.expert).toBe(true);
    expect(postedBodies[0]?.grader).toBe("Alex");

    await act(async () => {
      root.unmount();
      secretRoot.unmount();
    });
    container.remove();
    secretContainer.remove();
  });

  test("done means no row across probes (screens, pair, etc.) and rejected probes do not say Nothing waiting right now", async () => {
    mockAuthState = {
      secret: "tok-admin",
      mode: "account",
      email: "admin@example.com",
      displayName: "Devon",
      accessLevel: "admin",
      clearSecret: jest.fn(),
    };
    const jsonRes = (body: unknown, ok = true, status = 200) =>
      ({
        ok,
        status,
        json: async () => body,
        text: async () => JSON.stringify(body),
      }) as unknown as Response;

    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batches")) {
        return jsonRes({ grader: "Devon", batches: [] });
      }
      if (url.includes("/api/admin/ranking/grade-deck")) {
        return jsonRes({
          switch_on: true,
          slate_id: "2026-12-14",
          surface: "morning_opening",
          captured_at: "2026-12-14T15:15:00Z",
          ranker_version: "v1",
          already_graded: 1,
          items: [{ position: 1, item_key: "m1", title: "Card 1", probability: 0.5, card: { type: "event", data: {} } }],
        });
      }
      if (url.includes("/api/admin/ranking/pair-picks")) {
        return jsonRes({
          slate_id: "2026-12-14",
          surface: "morning_pair",
          current_grader: "user:101",
          picks: [{ pair: "p1", grader: "user:101" }],
        });
      }
      if (url.includes("/api/admin/ranking/pair")) {
        return jsonRes({
          slate_id: "2026-12-14",
          pair: "p1",
          captured_at: "2026-12-14T15:15:00Z",
          already_picked: true,
          left: [{ card: {} }],
          right: [{ card: {} }],
        });
      }
      if (url.includes("/api/admin/ranking/grouping-deck")) {
        throw new Error("groupings deck should not be probed");
      }
      if (url.includes("/api/containers/preview/kit-pages")) {
        return jsonRes({ status: "ready", deck_id: "kit-v2-test", pages: [{ slug: "a", title: "A", kicker: "K", variants: [] }] });
      }
      if (url.includes("surface=grade_containers_v2")) {
        return jsonRes([{ market_name: "a", reviewer: "admin@example.com", label: "Keep", label_metadata: { deck_id: "kit-v2-test", slug: "a", grade: "Keep", timestamp: "2026-12-14T19:00:00Z" } }]);
      }
      if (url.includes("surface=grade_containers_deck")) {
        return jsonRes(Array.from({ length: 20 }, (_, i) => ({ market_name: `c-${i}`, label_metadata: { deck_id: "containers-blind-20-2026-11-23" } })));
      }
      if (url.includes("surface=grade_forms_deck")) {
        return jsonRes([{ created_at: "2026-12-14T19:00:00Z", label_metadata: { ui_version: 2, timestamp: "2026-12-14T19:00:00Z", deck_id: "forms-blind-deck-2026-11-27", piles: [{ item_ids: Array.from({ length: 11 }, (_, i) => `f-${i}`) }] } }]);
      }
      if (url.includes("/api/admin/ranking/game-nuggets/deck")) {
        return jsonRes({ slate_id: "s1", surface: "game_nuggets", games_count: 1, games: [{ event_id: 1, nugget_count: 2, graded_count: 2 }], summary: { graded_count: 2 } });
      }
      if (url.includes("/api/admin/ranking/scout-deck")) {
        return jsonRes({ status: "ready", deck_date: "2026-12-14", items: [{ item_id: "sc-1" }] });
      }
      if (url.includes("surface=grade_scout_morning_deck")) {
        return jsonRes([{ market_name: "sc-1", label_metadata: { deck_date: "2026-12-14" } }]);
      }
      if (url.includes("/api/admin/ranking/screen-grades")) {
        return jsonRes({ week: "2026-w50", surface: "screens", screens: [{ n: 1, id: "s1", grades: { Devon: "good" } }] });
      }
      if (url.includes("/api/admin/ranking/screens")) {
        return jsonRes({ week: "2026-w50", screens: [{ n: 1, image: "/a.png" }] });
      }
      if (url.includes("surface=grade_sets_v2_deck")) {
        return jsonRes(Array.from({ length: 40 }, (_, i) => ({ market_name: `s-${i}`, label_metadata: { deck_id: "discover-blind-40-v2-2026-11-23" } })));
      }
      if (url.includes("/api/admin/ranking/size-pairs")) {
        return jsonRes({ slate_id: "size-pairs-v1", surface: "size_pairs", total_pairs: 2, graded_ids: ["1", "2"], pairs: [] });
      }
      return jsonRes({}, false, 404);
    }) as unknown as typeof fetch;

    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    await act(async () => {
      root.render(React.createElement(UnifiedLabelPage));
    });
    await flushEffects();

    expect(container.querySelectorAll('[data-testid="label-inbox-waiting"] [data-testid^="label-inbox-other-"]')).toHaveLength(0);
    expect(container.querySelectorAll('[data-testid="label-inbox-finished"] [data-testid^="label-inbox-other-"]').length).toBeGreaterThan(0);
    expect(container.querySelector('[data-testid="label-inbox-probe-error"]')).toBeNull();
    expect(container.textContent).toContain("Nothing waiting right now.");

    // Now simulate HTTP 500 across extra probes: must surface probe error and never claim Nothing waiting.
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batches")) {
        return jsonRes({ grader: "Devon", batches: [] });
      }
      return jsonRes({ detail: "boom" }, false, 500);
    }) as unknown as typeof fetch;

    const containerErr = document.createElement("div");
    document.body.appendChild(containerErr);
    const rootErr = createRoot(containerErr);
    await act(async () => {
      rootErr.render(React.createElement(UnifiedLabelPage));
    });
    await flushEffects();

    expect(containerErr.querySelector('[data-testid="label-inbox-probe-error"]')?.textContent).toContain("Couldn't check");
    expect(containerErr.textContent).not.toContain("Nothing waiting right now.");

    await act(async () => {
      root.unmount();
      rootErr.unmount();
    });
    container.remove();
    containerErr.remove();
  });

  test("inbox draws once after delayed checks settle or 2s timeout, with zero row movement and late rows excluded", async () => {
    mockAuthState = {
      secret: "tok-admin",
      mode: "account",
      email: "admin@example.com",
      displayName: "Devon",
      accessLevel: "admin",
      clearSecret: jest.fn(),
    };

    const jsonRes = (body: unknown, ok = true, status = 200) =>
      ({
        ok,
        status,
        json: async () => body,
        text: async () => JSON.stringify(body),
      }) as unknown as Response;

    let resolveScout!: (res: Response) => void;
    let resolveSizePairs!: (res: Response) => void;

    global.fetch = jest.fn((input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batches")) {
        return Promise.resolve(
          jsonRes({
            grader: "Devon",
            batches: [
              {
                batch_id: "b-open",
                surface: "label_claim",
                question_kind: "claim_truth",
                title: "Open Batch",
                short_label: "Short",
                intro: "Intro",
                example_count: 0,
                total_items: 5,
                completed_count: 0,
              },
              {
                batch_id: "b-done",
                surface: "label_claim",
                question_kind: "claim_truth",
                title: "Finished Batch",
                short_label: "Short",
                intro: "Intro",
                example_count: 0,
                total_items: 5,
                completed_count: 5,
              },
            ],
          }),
        );
      }
      if (url.includes("/api/admin/ranking/scout-deck")) {
        return new Promise<Response>((r) => {
          resolveScout = r;
        });
      }
      if (url.includes("surface=grade_scout_morning_deck")) {
        return Promise.resolve(jsonRes([]));
      }
      if (url.includes("/api/admin/ranking/size-pairs")) {
        return new Promise<Response>((r) => {
          resolveSizePairs = r;
        });
      }
      return Promise.resolve(jsonRes({}, false, 404));
    }) as unknown as typeof fetch;

    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    await act(async () => {
      root.render(React.createElement(UnifiedLabelPage));
    });
    await flushEffects();

    // Batch list resolved, but extra probes are still out: must hold initial draw rather than shift later.
    expect(container.querySelector('[data-testid="label-inbox-waiting"]')).toBeNull();
    expect(container.textContent).toContain("Loading labeling set");

    // Resolve Scout within the 2s window, leaving Size pairs still pending past 2s.
    await act(async () => {
      resolveScout(jsonRes({ status: "ready", deck_date: "2026-12-14", items: [{ item_id: "sc-1" }] }));
      await Promise.resolve();
    });
    await flushEffects();

    // Still holding until remaining check finishes or 2s deadline hits.
    expect(container.querySelector('[data-testid="label-inbox-waiting"]')).toBeNull();

    await act(async () => {
      jest.advanceTimersByTime(2000);
    });
    await flushEffects();

    // Drawn once at 2s: Open Batch + Scout in Waiting, Finished Batch in Finished, and 1 probe timeout warning.
    const snapshotOrder = Array.from(
      container.querySelectorAll('[data-testid="label-inbox-waiting"] > *, [data-testid="label-inbox-finished"] > *'),
    ).map((el) => el.textContent);
    expect(container.querySelector('[data-testid="label-inbox-other-scout"]')?.textContent).toContain("1 left");
    expect(container.querySelector('[data-testid="label-inbox-probe-error"]')?.textContent).toContain("Couldn't check 1");

    // Late check resolves after 2s: must NEVER enter the inbox or move any row on this visit.
    await act(async () => {
      resolveSizePairs(
        jsonRes({ slate_id: "size-pairs-v1", surface: "size_pairs", pass_threshold: 90, total_pairs: 100, graded_ids: [], pairs: [] }),
      );
      await Promise.resolve();
    });
    await flushEffects();

    expect(container.querySelector('[data-testid="label-inbox-other-size-pairs"]')).toBeNull();
    const afterLateOrder = Array.from(
      container.querySelectorAll('[data-testid="label-inbox-waiting"] > *, [data-testid="label-inbox-finished"] > *'),
    ).map((el) => el.textContent);
    expect(afterLateOrder).toEqual(snapshotOrder);

    // Tapping a second batch row after the first draw keeps the inbox mounted and never blanks to loading text.
    const finishedBtn = Array.from(
      container.querySelectorAll('[data-testid="label-inbox-finished"] button'),
    ).find((b) => b.textContent?.includes("Finished Batch")) as HTMLButtonElement | undefined;
    expect(finishedBtn).toBeTruthy();
    await act(async () => {
      finishedBtn?.click();
    });
    expect(container.textContent).not.toContain("Loading labeling set");
    expect(container.querySelector('[data-testid="label-inbox-waiting"]')).not.toBeNull();
    await flushEffects();
    expect(container.textContent).not.toContain("Loading labeling set");
    expect(container.querySelector('[data-testid="label-inbox-waiting"]')).not.toBeNull();

    await act(async () => {
      root.unmount();
    });
    container.remove();
  });

  it("Call 528: signed-in account mode keeps pair waiting for another grader or legacy response missing both identity fields", async () => {
    localStorage.setItem("bainluck_grader_name", "Devon");
    mockAuthState = {
      secret: "tok-owner",
      mode: "account",
      email: "owner@example.com",
      displayName: "Owner",
      accessLevel: "owner",
      clearSecret: jest.fn(),
    };

    for (const pairPicksBody of [
      { slate_id: "2026-12-14", surface: "morning_pair", current_grader: "user:202", picks: [{ pair: "p1", grader: "user:101" }] },
      { slate_id: "2026-12-14", surface: "morning_pair", picks: [{ pair: "p1", grader: "Devon" }] },
    ]) {
      const jsonRes = (body: unknown, ok = true, status = 200) =>
        ({
          ok,
          status,
          json: async () => body,
          text: async () => JSON.stringify(body),
        }) as unknown as Response;
      global.fetch = jest.fn(async (input: RequestInfo | URL) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes("/api/admin/ranking/label/batches")) {
          return jsonRes({ grader: "owner@example.com", batches: [] });
        }
        if (url.includes("/api/admin/ranking/pair-picks")) {
          return jsonRes(pairPicksBody);
        }
        if (url.includes("/api/admin/ranking/pair")) {
          return jsonRes({
            slate_id: "2026-12-14",
            pair: "p1",
            captured_at: "2026-12-14T15:15:00Z",
            left: [{ card: {} }],
            right: [{ card: {} }],
          });
        }
        return jsonRes({}, false, 404);
      }) as unknown as typeof fetch;

      const container = document.createElement("div");
      document.body.appendChild(container);
      const root = createRoot(container);
      await act(async () => {
        root.render(React.createElement(UnifiedLabelPage));
      });
      await flushEffects();
      await flushEffects();

      const pairRow = container.querySelector('[data-testid="label-inbox-waiting"] [data-testid="label-inbox-other-pair"]');
      expect(pairRow).not.toBeNull();
      expect(pairRow?.textContent).toContain("1 left");

      await act(async () => {
        root.unmount();
      });
      container.remove();
    }
  });
});
