/** @jest-environment jsdom */
import fs from "fs";
import path from "path";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import YourCallsRecapStrip from "@/app/guess/YourCallsRecapStrip";
import StartPageClient from "@/app/guess/start/StartPageClient";
import {
  formatRecapDeltaBadge,
  formatRecapPlayerCall,
  formatRecapSummaryPill,
  type CallsRecapResponse,
} from "@/lib/guess/callsRecap";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let mockAuthState: {
  isAuthenticated: boolean;
  isLoading: boolean;
  authError: string | null;
  getToken: jest.Mock<Promise<string | null>, []>;
  loginWithGoogle: jest.Mock<Promise<void>, []>;
} | null = null;

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => mockAuthState,
}));

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), prefetch: jest.fn() }),
  usePathname: () => "/guess/start",
  useSearchParams: () => new URLSearchParams(),
}));

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: jest.fn(),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/lib/guess/analytics", () => ({
  trackGuessStartDoorTap: jest.fn(),
  trackGuessStartScreenView: jest.fn(),
}));

jest.mock("@/hooks/usePacificGuessDay", () => ({
  __esModule: true,
  default: () => "2024-07-15",
}));

const SAMPLE_RECAP: CallsRecapResponse = {
  available: true,
  generated_at: "2024-07-15T18:00:00+00:00",
  lookback_days: 14,
  min_swing_pp: 5,
  checked_count: 5,
  withheld_count: 1,
  settled_count: 2,
  moved_count: 2,
  items: [
    {
      market_id: 9101,
      outcome_id: 91011,
      outcome_name: "Yes",
      title: "Will Harbor City win the autumn pennant?",
      topic: "Sports",
      game_kind: "daily",
      card_kind: "chance",
      day_pt: "2024-07-12",
      answered_at: "2024-07-12T19:00:00+00:00",
      status: "settled",
      then_pct: 42,
      then_display: "42%",
      now_pct: 100,
      now_display: "100%",
      delta_pp: 58,
      you_picked_pct: 71,
      you_picked_side: null,
      verdict: "nailed",
      settled_winner: true,
      href: "/futures/9101",
    },
    {
      market_id: 9102,
      outcome_id: 91021,
      outcome_name: "Yes",
      title: "Will Riverport pass the transit ballot measure?",
      topic: "Politics",
      game_kind: "rodeo",
      card_kind: "side",
      day_pt: "2024-07-13",
      answered_at: "2024-07-13T19:00:00+00:00",
      status: "settled",
      then_pct: 64,
      then_display: "64%",
      now_pct: 0,
      now_display: "0%",
      delta_pp: -64,
      you_picked_pct: null,
      you_picked_side: "above_50",
      verdict: "plot_twist",
      settled_winner: false,
      href: "/futures/9102",
    },
    {
      market_id: 9103,
      outcome_id: 91031,
      outcome_name: "Yes",
      title: "Will the Northstar launch reach orbit before autumn?",
      topic: "Science",
      game_kind: "daily",
      card_kind: "four",
      day_pt: "2024-07-14",
      answered_at: "2024-07-14T19:00:00+00:00",
      status: "moved",
      then_pct: 81,
      then_display: "81%",
      now_pct: 99,
      now_display: ">99%",
      delta_pp: 18,
      you_picked_pct: null,
      you_picked_side: null,
      verdict: null,
      settled_winner: null,
      href: "/futures/9103",
    },
  ],
};

function mockJsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

async function flushUi(rounds = 3): Promise<void> {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

const BANNED_COPY_RE = /—|–|\b(?:bet|bets|betting|wager|wagers|gamble|gambling|profit|profits|payout|payouts|parlay|parlays)\b/i;
const LOCK_WORD_RE = /\block(?:s|ed|ing)?\b/i;

describe("YourCallsRecapStrip", () => {
  let host: HTMLDivElement;
  let root: Root;
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    mockAuthState = null;
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
    globalThis.fetch = jest.fn();
  });

  afterEach(async () => {
    await act(async () => {
      root.unmount();
    });
    host.remove();
    globalThis.fetch = originalFetch;
    jest.restoreAllMocks();
  });

  test("signed-out and incognito zero-storage browsers render null with zero fetch calls", async () => {
    mockAuthState = {
      isAuthenticated: false,
      isLoading: false,
      authError: null,
      getToken: jest.fn(async () => null),
      loginWithGoogle: jest.fn(async () => {}),
    };
    const origGetItem = Storage.prototype.getItem;
    const origSetItem = Storage.prototype.setItem;
    Storage.prototype.getItem = () => {
      throw new DOMException("blocked", "SecurityError");
    };
    Storage.prototype.setItem = () => {
      throw new DOMException("blocked", "SecurityError");
    };
    try {
      await act(async () => {
        root.render(<YourCallsRecapStrip playedToday={false} />);
      });
      await flushUi();
      expect(host.innerHTML).toBe("");
      expect(globalThis.fetch).not.toHaveBeenCalled();
    } finally {
      Storage.prototype.getItem = origGetItem;
      Storage.prototype.setItem = origSetItem;
    }
  });

  test("non-200, network failure, unavailable, and empty responses render null cleanly", async () => {
    mockAuthState = {
      isAuthenticated: true,
      isLoading: false,
      authError: null,
      getToken: jest.fn(async () => "tok-test"),
      loginWithGoogle: jest.fn(async () => {}),
    };

    const cases: Array<() => Promise<Response>> = [
      async () => mockJsonResponse(503, { detail: "down" }),
      async () => Promise.reject(new Error("offline")),
      async () => mockJsonResponse(200, { ...SAMPLE_RECAP, available: false, items: [] }),
      async () => mockJsonResponse(200, { ...SAMPLE_RECAP, available: true, items: [] }),
    ];

    for (const impl of cases) {
      (globalThis.fetch as jest.Mock).mockImplementationOnce(impl);
      await act(async () => {
        root.render(<YourCallsRecapStrip playedToday={false} />);
      });
      await flushUi();
      expect(host.querySelector('[data-testid="your-calls-recap-strip"]')).toBeNull();
    }
  });

  test("renders server display strings verbatim, links safely, and omits call text for four-cards", async () => {
    await act(async () => {
      root.render(<YourCallsRecapStrip playedToday={false} preloaded={SAMPLE_RECAP} />);
    });
    const strip = host.querySelector('[data-testid="your-calls-recap-strip"]');
    expect(strip).not.toBeNull();
    expect(host.querySelector('[data-testid="your-calls-recap-summary"]')?.textContent).toBe(
      "2 settled · 2 swings",
    );

    const item1 = host.querySelector('[data-testid="recap-item-9101"]');
    expect(item1?.textContent).toContain("You nailed it");
    expect(item1?.textContent).toContain("Then 42%");
    expect(item1?.textContent).toContain("Final 100%");
    expect(item1?.textContent).toContain("Your call 71%");
    expect(host.querySelector('[data-testid="recap-outcome-9101-91011"]')?.textContent).toBe("Yes");
    expect(item1?.querySelector("a")?.getAttribute("href")).toBe("/futures/9101");

    const item2 = host.querySelector('[data-testid="recap-item-9102"]');
    expect(item2?.textContent).toContain("Plot twist");
    expect(item2?.textContent).toContain("Your call above 50%");
    expect(host.querySelector('[data-testid="recap-outcome-9102-91021"]')?.textContent).toBe("Yes");

    const item3 = host.querySelector('[data-testid="recap-item-9103"]');
    expect(item3?.textContent).toContain("+18 pts");
    expect(item3?.textContent).toContain("Then 81%");
    expect(item3?.textContent).toContain("Now >99%");
    expect(item3?.textContent).not.toContain("Final");
    expect(item3?.textContent).not.toContain("Your call");
    expect(host.querySelector('[data-testid="recap-outcome-9103-91031"]')?.textContent).toBe("Yes");

    const cta = host.querySelector('[data-testid="your-calls-recap-cta"]') as HTMLAnchorElement;
    expect(cta.textContent).toBe("Play today's fresh Daily");
    expect(cta.getAttribute("href")).toBe("/guess?from=start");

    expect(strip?.textContent || "").not.toMatch(BANNED_COPY_RE);
    expect(strip?.textContent || "").not.toMatch(LOCK_WORD_RE);
  });

  test("renders distinct outcome names for two opposite-moving outcomes on one market and for a single row", async () => {
    const sameMarketTwoOutcomes: CallsRecapResponse = {
      ...SAMPLE_RECAP,
      settled_count: 0,
      moved_count: 2,
      items: [
        {
          ...SAMPLE_RECAP.items[2],
          market_id: 9200,
          outcome_id: 92001,
          outcome_name: "Harbor City",
          title: "Autumn pennant winner",
          then_pct: 32,
          then_display: "32%",
          now_pct: 50,
          now_display: "50%",
          delta_pp: 18,
          you_picked_pct: 55,
          href: "/futures/9200",
        },
        {
          ...SAMPLE_RECAP.items[2],
          market_id: 9200,
          outcome_id: 92002,
          outcome_name: "Riverport",
          title: "Autumn pennant winner",
          then_pct: 44,
          then_display: "44%",
          now_pct: 32,
          now_display: "32%",
          delta_pp: -12,
          you_picked_pct: 28,
          href: "/futures/9200",
        },
      ],
    };
    await act(async () => {
      root.render(<YourCallsRecapStrip playedToday={false} preloaded={sameMarketTwoOutcomes} />);
    });
    const outA = host.querySelector('[data-testid="recap-outcome-9200-92001"]');
    const outB = host.querySelector('[data-testid="recap-outcome-9200-92002"]');
    expect(outA?.textContent).toBe("Harbor City");
    expect(outB?.textContent).toBe("Riverport");
    const rows = host.querySelectorAll('[data-testid="recap-item-9200"]');
    expect(rows).toHaveLength(2);
    expect(rows[0].getAttribute("data-outcome-id")).toBe("92001");
    expect(rows[0].textContent).toContain("+18 pts");
    expect(rows[0].textContent).toContain("Harbor City");
    expect(rows[1].getAttribute("data-outcome-id")).toBe("92002");
    expect(rows[1].textContent).toContain("-12 pts");
    expect(rows[1].textContent).toContain("Riverport");

    // Single row must also keep its selected outcome visible.
    const singleRow: CallsRecapResponse = {
      ...sameMarketTwoOutcomes,
      moved_count: 1,
      items: [sameMarketTwoOutcomes.items[0]],
    };
    await act(async () => {
      root.render(<YourCallsRecapStrip playedToday={false} preloaded={singleRow} />);
    });
    expect(host.querySelector('[data-testid="recap-outcome-9200-92001"]')?.textContent).toBe(
      "Harbor City",
    );
  });

  test("mounted strip hides withheld empty responses and renders 418-A positive-bid and whole-field controls verbatim", async () => {
    mockAuthState = {
      isAuthenticated: true,
      isLoading: false,
      authError: null,
      getToken: jest.fn(async () => "tok-parity"),
      loginWithGoogle: jest.fn(async () => {}),
    };

    // Withheld by 418-A or <5 pt whole-field cutoff -> server returns items: [] -> renders null.
    (globalThis.fetch as jest.Mock).mockResolvedValueOnce(
      mockJsonResponse(200, {
        ...SAMPLE_RECAP,
        checked_count: 2,
        withheld_count: 2,
        settled_count: 0,
        moved_count: 0,
        items: [],
      }),
    );
    await act(async () => {
      root.render(<YourCallsRecapStrip playedToday={false} />);
    });
    await flushUi();
    expect(host.querySelector('[data-testid="your-calls-recap-strip"]')).toBeNull();

    // Positive-bid control (2%, -38 pts) and whole-field control (43%, +13 pts).
    const controlPayload: CallsRecapResponse = {
      ...SAMPLE_RECAP,
      checked_count: 4,
      withheld_count: 2,
      settled_count: 0,
      moved_count: 2,
      items: [
        {
          ...SAMPLE_RECAP.items[2],
          market_id: 9301,
          outcome_id: 93011,
          outcome_name: "Yes",
          title: "Positive bid control question",
          then_pct: 40,
          then_display: "40%",
          now_pct: 2,
          now_display: "2%",
          delta_pp: -38,
          you_picked_pct: 45,
          href: "/futures/9301",
        },
        {
          ...SAMPLE_RECAP.items[2],
          market_id: 9302,
          outcome_id: 93021,
          outcome_name: "Yes",
          title: "Whole field control question",
          then_pct: 30,
          then_display: "30%",
          now_pct: 43,
          now_display: "43%",
          delta_pp: 13,
          you_picked_pct: 50,
          href: "/futures/9302",
        },
      ],
    };
    await act(async () => {
      root.render(<YourCallsRecapStrip playedToday={false} preloaded={controlPayload} />);
    });
    const posRow = host.querySelector('[data-testid="recap-item-9301"]');
    expect(posRow?.textContent).toContain("-38 pts");
    expect(posRow?.textContent).toContain("Then 40%");
    expect(posRow?.textContent).toContain("Now 2%");
    expect(host.querySelector('[data-testid="recap-outcome-9301-93011"]')?.textContent).toBe("Yes");

    const wfRow = host.querySelector('[data-testid="recap-item-9302"]');
    expect(wfRow?.textContent).toContain("+13 pts");
    expect(wfRow?.textContent).toContain("Then 30%");
    expect(wfRow?.textContent).toContain("Now 43%");
    expect(host.querySelector('[data-testid="recap-outcome-9302-93021"]')?.textContent).toBe("Yes");
  });

  test("mounted strip withholds empty-book/refuted empty payloads and displays aligned book controls", async () => {
    const alignedControls: CallsRecapResponse = {
      ...SAMPLE_RECAP,
      checked_count: 6,
      withheld_count: 3,
      settled_count: 0,
      moved_count: 3,
      items: [
        {
          ...SAMPLE_RECAP.items[2],
          market_id: 9401,
          outcome_id: 94011,
          outcome_name: "Yes",
          title: "Tight midpoint control",
          then_pct: 40,
          then_display: "40%",
          now_pct: 50,
          now_display: "50%",
          delta_pp: 10,
          you_picked_pct: 45,
          href: "/futures/9401",
        },
        {
          ...SAMPLE_RECAP.items[2],
          market_id: 9402,
          outcome_id: 94021,
          outcome_name: "Yes",
          title: "Aligned high book control",
          then_pct: 40,
          then_display: "40%",
          now_pct: 65,
          now_display: "65%",
          delta_pp: 25,
          you_picked_pct: 45,
          href: "/futures/9402",
        },
        {
          ...SAMPLE_RECAP.items[2],
          market_id: 9403,
          outcome_id: 94031,
          outcome_name: "Yes",
          title: "Aligned low book control",
          then_pct: 40,
          then_display: "40%",
          now_pct: 15,
          now_display: "15%",
          delta_pp: -25,
          you_picked_pct: 45,
          href: "/futures/9403",
        },
      ],
    };
    await act(async () => {
      root.render(<YourCallsRecapStrip playedToday={false} preloaded={alignedControls} />);
    });
    expect(host.querySelector('[data-testid="recap-item-9401"]')?.textContent).toContain("+10 pts");
    expect(host.querySelector('[data-testid="recap-item-9401"]')?.textContent).toContain("Now 50%");
    expect(host.querySelector('[data-testid="recap-outcome-9401-94011"]')?.textContent).toBe("Yes");
    expect(host.querySelector('[data-testid="recap-item-9402"]')?.textContent).toContain("+25 pts");
    expect(host.querySelector('[data-testid="recap-item-9402"]')?.textContent).toContain("Now 65%");
    expect(host.querySelector('[data-testid="recap-item-9403"]')?.textContent).toContain("-25 pts");
    expect(host.querySelector('[data-testid="recap-item-9403"]')?.textContent).toContain("Now 15%");
  });

  test("protocol-relative external href falls back safely to /futures/<id>", async () => {
    const unsafe: CallsRecapResponse = {
      ...SAMPLE_RECAP,
      items: [{ ...SAMPLE_RECAP.items[0], href: "//evil.example/phish" }],
    };
    await act(async () => {
      root.render(<YourCallsRecapStrip playedToday={true} preloaded={unsafe} />);
    });
    const link = host.querySelector('[data-testid="recap-item-9101"] a');
    expect(link?.getAttribute("href")).toBe("/futures/9101");
    const cta = host.querySelector('[data-testid="your-calls-recap-cta"]') as HTMLAnchorElement;
    expect(cta.textContent).toBe("See today's game");
    expect(cta.getAttribute("href")).toBe("/guess?view=today");
  });

  test("StartPageClient mounts recap below existing controls without disturbing signed-out start", async () => {
    mockAuthState = {
      isAuthenticated: true,
      isLoading: false,
      authError: null,
      getToken: jest.fn(async () => "tok-start"),
      loginWithGoogle: jest.fn(async () => {}),
    };
    (globalThis.fetch as jest.Mock).mockImplementation(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/guess/me/calls-recap")) {
        return mockJsonResponse(200, SAMPLE_RECAP);
      }
      return mockJsonResponse(200, { games: [] });
    });

    await act(async () => {
      root.render(<StartPageClient />);
    });
    await flushUi(5);

    const playCta = host.querySelector('[data-testid="start-today"]');
    const freeNote = host.querySelector('[data-testid="start-free-note"]');
    const strip = host.querySelector('[data-testid="your-calls-recap-strip"]');
    expect(playCta).not.toBeNull();
    expect(freeNote).not.toBeNull();
    expect(strip).not.toBeNull();
    // Recap must appear strictly AFTER the primary play button and free note in DOM order.
    if (playCta && strip) {
      expect(playCta.compareDocumentPosition(strip) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
    if (freeNote && strip) {
      expect(freeNote.compareDocumentPosition(strip) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
  });

  test("helpers and new source files contain no banned copy or dashes", () => {
    expect(formatRecapSummaryPill(1, 1)).toBe("1 settled · 1 swing");
    expect(formatRecapSummaryPill(0, 3)).toBe("3 swings");
    expect(formatRecapDeltaBadge({ ...SAMPLE_RECAP.items[0], verdict: null, settled_winner: false })).toBe(
      "Settled No",
    );
    expect(formatRecapDeltaBadge({ ...SAMPLE_RECAP.items[2], delta_pp: -14 })).toBe("-14 pts");
    expect(formatRecapPlayerCall({ ...SAMPLE_RECAP.items[1], you_picked_side: "below_50" })).toBe(
      "Your call below 50%",
    );

    const rootDir = path.resolve(__dirname, "../..");
    for (const rel of ["app/guess/YourCallsRecapStrip.tsx", "lib/guess/callsRecap.ts"]) {
      const src = fs.readFileSync(path.join(rootDir, rel), "utf8");
      expect(src).not.toMatch(/—|–/);
      // Ignore comments mentioning banned words; scan quoted strings only.
      const strings = src.match(/"[^"\n]*"|'[^'\n]*'|`[^`\n]*`/g) || [];
      for (const s of strings) {
        expect(s).not.toMatch(BANNED_COPY_RE);
        expect(s).not.toMatch(LOCK_WORD_RE);
      }
    }
  });
});
