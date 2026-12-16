/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { TextEncoder } from "node:util";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
if (!globalThis.TextEncoder) {
  (globalThis as unknown as { TextEncoder: typeof TextEncoder }).TextEncoder = TextEncoder;
}

const stableRouter = { push: jest.fn(), replace: jest.fn(), back: jest.fn() };
const stableSearchParams = new URLSearchParams();

jest.mock("next/navigation", () => ({
  useRouter: () => stableRouter,
  usePathname: () => "/grade",
  useSearchParams: () => stableSearchParams,
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

let mockAuth: {
  secret: string;
  mode: "account" | "secret";
  email: string | null;
  displayName: string | null;
  accessLevel: "reader" | "labeler" | "admin" | "owner" | null;
  clearSecret: jest.Mock;
} = {
  secret: "tok-non-owner",
  mode: "account",
  email: "devon@example.com",
  displayName: "Devon",
  accessLevel: "admin",
  clearSecret: jest.fn(),
};

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) =>
    React.createElement(React.Fragment, null, children),
  useAdminAuth: () => mockAuth,
}));

import GradeContainersDeckPage from "@/app/grade/containers/page";
import GradeContainersV2Page from "@/app/grade/containers-v2/page";
import GradeFormsDeckPage from "@/app/grade/forms/page";
import GradeSetsV2DeckPage from "@/app/grade/sets-v2/page";
import GradeScoutPage from "@/app/grade/scout/page";
import {
  matchesGradingReviewerRow,
  resolveGradingPostReviewer,
  scopedDraftStorageKey,
} from "@/lib/ranking/reviewerIdentity";

async function flushEffects(rounds = 8) {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

describe("Call 377 item 4 (#14562): grading pages stop sending fixed owner/admin reviewer names", () => {
  const origFetch = global.fetch;

  beforeEach(() => {
    window.localStorage.clear();
    mockAuth = {
      secret: "tok-non-owner",
      mode: "account",
      email: "devon@example.com",
      displayName: "Devon",
      accessLevel: "admin",
      clearSecret: jest.fn(),
    };
  });

  afterEach(() => {
    global.fetch = origFetch;
    jest.restoreAllMocks();
  });

  test("resolver omits fixed reviewer for owner and resolves account email for non-owner admin", () => {
    expect(
      resolveGradingPostReviewer({
        mode: "account",
        accessLevel: "owner",
        email: "owner@example.com",
      }),
    ).toBeUndefined();
    expect(
      resolveGradingPostReviewer({
        mode: "account",
        accessLevel: "admin",
        email: "devon@example.com",
      }),
    ).toBe("devon@example.com");
    expect(
      resolveGradingPostReviewer({
        mode: "account",
        accessLevel: "admin",
        email: "devon@example.com",
        explicitReviewer: "alex",
      }),
    ).toBe("devon@example.com");
    expect(
      matchesGradingReviewerRow("alex", {
        mode: "account",
        accessLevel: "admin",
        email: "devon@example.com",
      }),
    ).toBe(false);
    expect(
      matchesGradingReviewerRow("devon@example.com", {
        mode: "account",
        accessLevel: "admin",
        email: "devon@example.com",
      }),
    ).toBe(true);
  });

  test("Containers, Containers v2, Forms, Sets v2, and Scout never POST reviewer='alex' or 'admin'", async () => {
    const postedBodies: Array<Record<string, unknown>> = [];
    const jsonRes = (body: unknown) =>
      ({ ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body) }) as unknown as Response;

    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (init?.method === "POST" && url.includes("/api/admin/ranking-judgments")) {
        postedBodies.push(JSON.parse(String(init.body || "{}")));
        return jsonRes({ id: postedBodies.length });
      }
      if (url.includes("/api/containers/preview/kit-pages")) {
        return jsonRes({
          status: "ready",
          deck_id: "kit-v2-test",
          snapshot_captured_at: "2026-06-15T06:00:00Z",
          coverage_partial: false,
          pages: [
            {
              kit_page_version: 1,
              state: "preview",
              slug: "meadowlark-cup",
              family_fingerprint: "ffp-1",
              page_fingerprint: "pfp-1",
              title: "Meadowlark Cup",
              subtitle: "League leaders",
              kicker: "CHAMPIONSHIP",
              variants: ["hero"],
              sections: [],
            },
          ],
        });
      }
      if (url.includes("/api/admin/ranking/scout-deck")) {
        return jsonRes({
          status: "ready",
          deck_date: "2026-06-15",
          staged_count: 1,
          decoy_count: 1,
          total_count: 2,
          sealed_key_sha256: "sealed-sha",
          message: null,
          items: [
            {
              item_id: "scout-1",
              title: "Meadowlark Cup Semifinals",
              kicker: "WEEKLY",
              category: "Sports",
              summary: "Preview",
              look: "bars",
              member_count: 1,
              members: [
                {
                  title: "Owls win",
                  leading_outcome: "Yes",
                  probability: 0.61,
                  change_24h: 0.02,
                  image_url: null,
                },
              ],
            },
          ],
        });
      }
      if (url.includes("/api/admin/ranking-judgments")) {
        // Seed one owner row that must NOT overwrite non-owner admin's own progress.
        return jsonRes({
          judgments: [
            {
              market_name: "c01",
              reviewer: "alex",
              label: "Keep",
              label_metadata: { item_id: "c01", grade: "Keep", timestamp: "2026-06-15T05:00:00Z" },
            },
          ],
          count: 1,
        });
      }
      return jsonRes({});
    }) as unknown as typeof fetch;

    for (const [Comp, buttonName] of [
      [GradeContainersDeckPage, "Keep"],
      [GradeContainersV2Page, "Keep"],
      [GradeSetsV2DeckPage, "Keep"],
      [GradeScoutPage, "Keep"],
    ] as const) {
      const host = document.createElement("div");
      document.body.appendChild(host);
      const root = createRoot(host);
      await act(async () => {
        root.render(React.createElement(Comp));
      });
      await flushEffects();
      const btn = Array.from(host.querySelectorAll("button")).find((b) =>
        b.textContent?.trim().startsWith(buttonName),
      ) as HTMLButtonElement;
      expect(btn).toBeTruthy();
      await act(async () => {
        btn.click();
      });
      await flushEffects();
      act(() => root.unmount());
      host.remove();
    }

    // Forms: add card into New pile, then Save draft.
    const formsHost = document.createElement("div");
    document.body.appendChild(formsHost);
    const formsRoot = createRoot(formsHost);
    await act(async () => {
      formsRoot.render(React.createElement(GradeFormsDeckPage));
    });
    await flushEffects();
    const newPileBtn = formsHost.querySelector('[data-testid="quick-place-new-pile"]') as HTMLButtonElement;
    expect(newPileBtn).toBeTruthy();
    await act(async () => {
      newPileBtn.click();
    });
    await flushEffects();
    const saveDraftBtn = formsHost.querySelector('[data-testid="save-piles-btn"]') as HTMLButtonElement;
    expect(saveDraftBtn).toBeTruthy();
    await act(async () => {
      saveDraftBtn.click();
    });
    await flushEffects();
    act(() => formsRoot.unmount());
    formsHost.remove();

    expect(postedBodies).toHaveLength(5);
    for (const body of postedBodies) {
      expect(body.reviewer).toBe("devon@example.com");
      expect(body.reviewer).not.toBe("alex");
      expect(body.reviewer).not.toBe("admin");
    }

    // Also verify owner session omits any hardcoded reviewer key rather than sending "alex" or "admin".
    postedBodies.length = 0;
    mockAuth = {
      secret: "tok-owner",
      mode: "account",
      email: "owner@example.com",
      displayName: "Alex",
      accessLevel: "owner",
      clearSecret: jest.fn(),
    };
    const ownerHost = document.createElement("div");
    document.body.appendChild(ownerHost);
    const ownerRoot = createRoot(ownerHost);
    await act(async () => {
      ownerRoot.render(React.createElement(GradeContainersDeckPage));
    });
    await flushEffects();
    const ownerKeep = Array.from(ownerHost.querySelectorAll("button")).find((b) =>
      b.textContent?.trim().startsWith("Keep"),
    ) as HTMLButtonElement;
    await act(async () => {
      ownerKeep.click();
    });
    await flushEffects();
    act(() => ownerRoot.unmount());
    ownerHost.remove();
    expect(postedBodies).toHaveLength(1);
    expect(postedBodies[0].reviewer).toBeUndefined();
  });

  test("Containers v2 shows 0/5 for non-owner account with email=null instead of leaking other graders' rows", async () => {
    mockAuth = {
      secret: "tok-no-email",
      mode: "account",
      email: null,
      displayName: "Devon",
      accessLevel: "admin",
      clearSecret: jest.fn(),
    };
    const pages = Array.from({ length: 5 }, (_, i) => ({
      kit_page_version: 1,
      state: "preview",
      slug: `meadowlark-${i + 1}`,
      family_fingerprint: `ffp-${i + 1}`,
      page_fingerprint: `pfp-${i + 1}`,
      title: `Meadowlark Page ${i + 1}`,
      subtitle: "League leaders",
      kicker: "CHAMPIONSHIP",
      variants: ["hero"],
      sections: [],
    }));
    const mayaRows = pages.map((p) => ({
      market_name: p.slug,
      reviewer: "maya@example.com",
      label: "Keep",
      label_metadata: { deck_id: "kit-v2-null-email", slug: p.slug, grade: "Keep", timestamp: "2026-06-15T05:00:00Z" },
    }));
    const jsonRes = (body: unknown) =>
      ({ ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body) }) as unknown as Response;

    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/containers/preview/kit-pages")) {
        return jsonRes({ status: "ready", deck_id: "kit-v2-null-email", coverage_partial: false, pages });
      }
      if (url.includes("/api/admin/ranking-judgments")) {
        return jsonRes({ judgments: mayaRows, count: mayaRows.length });
      }
      return jsonRes({});
    }) as unknown as typeof fetch;

    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    await act(async () => {
      root.render(React.createElement(GradeContainersV2Page));
    });
    await flushEffects();

    expect(host.textContent).toContain("0/5");
    expect(host.textContent).not.toContain("5/5");
    act(() => root.unmount());
    host.remove();
  });

  test("scopedDraftStorageKey returns null when non-owner account lacks email, isolating no-email browser drafts", async () => {
    expect(scopedDraftStorageKey("slot", { mode: "account", accessLevel: "admin", email: null })).toBeNull();
    expect(scopedDraftStorageKey("slot", { mode: "account", accessLevel: "admin", email: "  " })).toBeNull();
    expect(scopedDraftStorageKey("slot", { mode: "account", accessLevel: "admin", email: "Devon@Example.com" })).toBe(
      "slot:devon@example.com",
    );
    expect(scopedDraftStorageKey("slot", { mode: "account", accessLevel: "owner", email: null })).toBe("slot");

    const pages = Array.from({ length: 5 }, (_, i) => ({
      kit_page_version: 1,
      state: "preview",
      slug: `heron-${i + 1}`,
      family_fingerprint: `hffp-${i + 1}`,
      page_fingerprint: `hpfp-${i + 1}`,
      title: `Heron Page ${i + 1}`,
      subtitle: "League leaders",
      kicker: "CHAMPIONSHIP",
      variants: ["hero"],
      sections: [],
    }));
    const jsonRes = (body: unknown) =>
      ({ ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body) }) as unknown as Response;

    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/containers/preview/kit-pages")) {
        return jsonRes({ status: "ready", deck_id: "kit-v2-draft-iso", coverage_partial: false, pages });
      }
      if (url.includes("/api/admin/ranking-judgments")) {
        return jsonRes({ judgments: [], count: 0 });
      }
      return jsonRes({ ok: true });
    }) as unknown as typeof fetch;

    // Account A (no email): grade 1 page
    mockAuth = {
      secret: "tok-a-no-email",
      mode: "account",
      email: null,
      displayName: "Account A",
      accessLevel: "admin",
      clearSecret: jest.fn(),
    };
    const hostA = document.createElement("div");
    document.body.appendChild(hostA);
    const rootA = createRoot(hostA);
    await act(async () => {
      rootA.render(React.createElement(GradeContainersV2Page));
    });
    await flushEffects();
    const keepBtn = Array.from(hostA.querySelectorAll("button")).find((b) =>
      b.textContent?.trim().startsWith("Keep"),
    ) as HTMLButtonElement | undefined;
    expect(keepBtn).toBeDefined();
    await act(async () => {
      keepBtn?.click();
    });
    await flushEffects();
    expect(hostA.textContent).toContain("1/5");
    act(() => rootA.unmount());
    hostA.remove();

    // Account B (also no email) in the same browser with empty server reply must start at 0/5, not 1/5
    mockAuth = {
      secret: "tok-b-no-email",
      mode: "account",
      email: null,
      displayName: "Account B",
      accessLevel: "admin",
      clearSecret: jest.fn(),
    };
    const hostB = document.createElement("div");
    document.body.appendChild(hostB);
    const rootB = createRoot(hostB);
    await act(async () => {
      rootB.render(React.createElement(GradeContainersV2Page));
    });
    await flushEffects();
    expect(hostB.textContent).toContain("0/5");
    expect(hostB.textContent).not.toContain("1/5");
    act(() => rootB.unmount());
    hostB.remove();
  });
});
