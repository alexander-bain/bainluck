/** @jest-environment jsdom */
import fs from "fs";
import path from "path";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import LiveCallsPulseCard from "@/app/guess/LiveCallsPulseCard";
import {
  fetchDailyLivePulse,
  formatLivePulseBadge,
  safeLivePulseHref,
  type LivePulseItem,
  type LivePulseResponse,
} from "@/lib/guess/livePulse";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const SETTLED_ITEM: LivePulseItem = {
  card_id: "card-settled-1",
  market_id: 5001,
  outcome_name: "Yes",
  title: "Will Harbor City clinch the conference title?",
  status: "settled",
  frozen_percent: 62,
  frozen_display: "62%",
  now_percent: 100,
  now_display: "100%",
  delta_pp: 38,
  closes_at: null,
  href: "/futures/5001",
};

const MOVED_ITEM: LivePulseItem = {
  card_id: "card-moved-2",
  market_id: 5002,
  outcome_name: "Northside",
  title: "Will Northside finish inside the top four?",
  status: "moved",
  frozen_percent: 88,
  frozen_display: "88%",
  now_percent: 99,
  now_display: ">99%",
  delta_pp: 11,
  closes_at: "2026-12-31T22:00:00+00:00",
  href: "/futures/5002",
};

const CLOSING_ITEM: LivePulseItem = {
  card_id: "card-closing-3",
  market_id: 5003,
  outcome_name: "Riverton",
  title: "Riverton vs. Westbay opener",
  status: "closing_soon",
  frozen_percent: 51,
  frozen_display: "51%",
  now_percent: 51,
  now_display: "51%",
  delta_pp: 0,
  closes_at: "2026-12-31T02:00:00+00:00",
  href: "/events/7701",
};

const EXTRA_FOURTH_ITEM: LivePulseItem = {
  card_id: "card-extra-4",
  market_id: 5004,
  outcome_name: "Yes",
  title: "Fourth card that must be capped at three",
  status: "moved",
  frozen_percent: 40,
  frozen_display: "40%",
  now_percent: 31,
  now_display: "31%",
  delta_pp: -9,
  closes_at: null,
  href: "/futures/5004",
};

const SAMPLE_PULSE: LivePulseResponse = {
  day: "2026-12-30",
  frozen_at: "2026-12-30T12:00:00+00:00",
  checked_at: "2026-12-30T20:00:00+00:00",
  items: [SETTLED_ITEM, MOVED_ITEM, CLOSING_ITEM],
};

function mount(node: React.ReactElement): { host: HTMLDivElement; root: Root } {
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  act(() => {
    root.render(node);
  });
  return { host, root };
}

function unmount(mounted: { host: HTMLDivElement; root: Root }): void {
  act(() => {
    mounted.root.unmount();
  });
  mounted.host.remove();
}

describe("LiveCallsPulseCard (#15273 Beat 4)", () => {
  const originalFetch = global.fetch;

  afterEach(() => {
    global.fetch = originalFetch;
    localStorage.clear();
    sessionStorage.clear();
    jest.restoreAllMocks();
  });

  it("renders settled, moved >99%, and closing soon cards verbatim with return prompt", () => {
    const mounted = mount(
      <LiveCallsPulseCard dayPt="2026-12-30" preloaded={SAMPLE_PULSE} />
    );
    try {
      const text = mounted.host.textContent || "";
      expect(mounted.host.querySelector('[data-testid="live-calls-pulse-card"]')).not.toBeNull();
      expect(text).toContain("Watch Your Live Calls Tomorrow");
      expect(text).toContain(
        "These numbers keep moving live — come back tomorrow to see how your 15 calls aged"
      );

      // Settled card
      expect(
        mounted.host.querySelector('[data-testid="live-pulse-badge-5001"]')?.textContent
      ).toBe("Settled Yes");
      expect(
        mounted.host.querySelector('[data-testid="live-pulse-move-5001"]')?.textContent
      ).toContain("Then 62%→Final 100%");

      // Moved near-certain card prints server `>99%` verbatim (never re-rounded to 100%)
      expect(
        mounted.host.querySelector('[data-testid="live-pulse-badge-5002"]')?.textContent
      ).toBe("+11 pts");
      const movedLine =
        mounted.host.querySelector('[data-testid="live-pulse-move-5002"]')?.textContent || "";
      expect(movedLine).toContain("88%");
      expect(movedLine).toContain(">99%");
      expect(movedLine).not.toContain("100%");

      // Closing soon card links to /events/7701
      expect(
        mounted.host.querySelector('[data-testid="live-pulse-badge-5003"]')?.textContent
      ).toBe("Closing soon");
      const links = Array.from(mounted.host.querySelectorAll("a")).map((a) =>
        a.getAttribute("href")
      );
      expect(links).toEqual(["/futures/5001", "/futures/5002", "/events/7701"]);

      // No action row rendered when callbacks omitted.
      expect(
        mounted.host.querySelector('[data-testid="live-calls-pulse-actions"]')
      ).toBeNull();
    } finally {
      unmount(mounted);
    }
  });

  it("caps displayed cards at 3 and formats negative moves and settled losses", () => {
    const loss: LivePulseItem = {
      ...SETTLED_ITEM,
      card_id: "card-loss",
      market_id: 5010,
      now_percent: 0,
      now_display: "0%",
      delta_pp: -62,
    };
    expect(formatLivePulseBadge(loss)).toBe("Settled No");
    expect(formatLivePulseBadge(EXTRA_FOURTH_ITEM)).toBe("-9 pts");

    const mounted = mount(
      <LiveCallsPulseCard
        dayPt="2026-12-30"
        preloaded={{
          ...SAMPLE_PULSE,
          items: [SETTLED_ITEM, MOVED_ITEM, CLOSING_ITEM, EXTRA_FOURTH_ITEM],
        }}
      />
    );
    try {
      const items = mounted.host.querySelectorAll('[data-testid="live-calls-pulse-list"] > li');
      expect(items).toHaveLength(3);
      expect(mounted.host.textContent).not.toContain("Fourth card");
    } finally {
      unmount(mounted);
    }
  });

  it("wires optional callback slots with >=44px buttons", () => {
    const onSaveCalls = jest.fn();
    const onRemindTomorrow = jest.fn();
    const onGetApp = jest.fn();

    const mounted = mount(
      <LiveCallsPulseCard
        dayPt="2026-12-30"
        preloaded={SAMPLE_PULSE}
        onSaveCalls={onSaveCalls}
        onRemindTomorrow={onRemindTomorrow}
        onGetApp={onGetApp}
      />
    );
    try {
      const saveBtn = mounted.host.querySelector(
        '[data-testid="live-pulse-save-calls"]'
      ) as HTMLButtonElement;
      const remindBtn = mounted.host.querySelector(
        '[data-testid="live-pulse-remind-tomorrow"]'
      ) as HTMLButtonElement;
      const appBtn = mounted.host.querySelector(
        '[data-testid="live-pulse-get-app"]'
      ) as HTMLButtonElement;

      expect(saveBtn.className).toContain("min-h-[44px]");
      expect(remindBtn.className).toContain("min-h-[44px]");
      expect(appBtn.className).toContain("min-h-[44px]");

      act(() => {
        saveBtn.click();
        remindBtn.click();
        appBtn.click();
      });
      expect(onSaveCalls).toHaveBeenCalledTimes(1);
      expect(onRemindTomorrow).toHaveBeenCalledTimes(1);
      expect(onGetApp).toHaveBeenCalledTimes(1);
    } finally {
      unmount(mounted);
    }
  });

  it("hides cleanly on empty items, invalid day, HTTP error, and network failure", async () => {
    const emptyMounted = mount(
      <LiveCallsPulseCard
        dayPt="2026-12-30"
        preloaded={{ ...SAMPLE_PULSE, items: [] }}
      />
    );
    try {
      expect(emptyMounted.host.innerHTML).toBe("");
    } finally {
      unmount(emptyMounted);
    }

    const fetchMock = jest.fn();
    global.fetch = fetchMock as unknown as typeof fetch;

    // Invalid day never calls fetch.
    expect(await fetchDailyLivePulse("../bad")).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();

    // Network error fails closed to null.
    fetchMock.mockRejectedValueOnce(new Error("offline"));
    expect(await fetchDailyLivePulse("2026-12-30")).toBeNull();

    // 503 fails closed to null.
    fetchMock.mockResolvedValueOnce({ ok: false, status: 503 });
    expect(await fetchDailyLivePulse("2026-12-30")).toBeNull();

    // Valid response uses credentials: "omit" and zero storage writes.
    fetchMock.mockResolvedValueOnce({
      ok: true,
      json: async () => SAMPLE_PULSE,
    });
    const out = await fetchDailyLivePulse("2026-12-30");
    expect(out?.items).toHaveLength(3);
    expect(fetchMock).toHaveBeenLastCalledWith(
      expect.stringContaining("/api/guess/daily/2026-12-30/live-pulse"),
      expect.objectContaining({
        method: "GET",
        credentials: "omit",
        cache: "no-store",
      })
    );
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
  });

  it("fetches on mount when preloaded is omitted and hides on failure", async () => {
    const fetchMock = jest.fn().mockRejectedValueOnce(new Error("boom"));
    global.fetch = fetchMock as unknown as typeof fetch;

    const mounted = mount(<LiveCallsPulseCard dayPt="2026-12-30" />);
    try {
      await act(async () => {
        await Promise.resolve();
        await Promise.resolve();
      });
      expect(fetchMock).toHaveBeenCalledTimes(1);
      expect(mounted.host.innerHTML).toBe("");
    } finally {
      unmount(mounted);
    }
  });

  it("sanitizes unsafe href values to /futures/<market_id>", () => {
    expect(safeLivePulseHref({ ...SETTLED_ITEM, href: "javascript:alert(1)" })).toBe(
      "/futures/5001"
    );
    expect(safeLivePulseHref({ ...SETTLED_ITEM, href: "//evil.example/futures/5001" })).toBe(
      "/futures/5001"
    );
    expect(safeLivePulseHref(CLOSING_ITEM)).toBe("/events/7701");
  });

  it("enforces design-system tokens, >=12px text, reduced motion, zero storage, and clean copy", () => {
    const root = path.resolve(__dirname, "../..");
    const cardSrc = fs.readFileSync(
      path.join(root, "app/guess/LiveCallsPulseCard.tsx"),
      "utf8"
    );
    const clientSrc = fs.readFileSync(
      path.join(root, "lib/guess/livePulse.ts"),
      "utf8"
    );
    const combined = `${cardSrc}\n${clientSrc}`.replace(
      /\/\*[\s\S]*?\*\/|^\s*\/\/.*$/gm,
      ""
    );

    // No raw Tailwind palette classes.
    expect(cardSrc).not.toMatch(
      /\b(?:bg|text|border)-(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose|white|black)(?:-\d+|\b)/
    );
    // >=12px text floor.
    expect(cardSrc).not.toMatch(/text-\[(?:[0-9]|1[01])px\]/);
    // >=44px tap targets and reduced-motion classes.
    expect(cardSrc).toContain("min-h-[44px]");
    expect(cardSrc).toContain("motion-reduce:transition-none");
    // Zero cookies / storage / client-side rounding.
    expect(combined).not.toMatch(/localStorage|sessionStorage|document\.cookie/);
    expect(combined).not.toMatch(/\bMath\.round\b|\.toFixed\(/);
    // Zero banned copy or "question" synonym.
    const lowered = cardSrc.toLowerCase();
    for (const banned of ["question", "price", "stale", "accuracy", "quote", "gambl", "wager"]) {
      expect(lowered).not.toContain(banned);
    }
  });
});
