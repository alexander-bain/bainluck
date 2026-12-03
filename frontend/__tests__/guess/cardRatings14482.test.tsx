import fs from "fs";
import path from "path";

import { loadCardVote, saveCardVote, submitCardRating } from "@/lib/guess/api";

describe("/guess per-card and per-roast ratings (#14482 Part 2)", () => {
  const origFetch = globalThis.fetch;
  const origWindow = (globalThis as { window?: unknown }).window;

  afterEach(() => {
    globalThis.fetch = origFetch;
    if (origWindow === undefined) {
      delete (globalThis as { window?: unknown }).window;
    } else {
      (globalThis as { window?: unknown }).window = origWindow;
    }
  });

  it("persists one localStorage vote per (day, cardId, target)", () => {
    const store = new Map<string, string>();
    (globalThis as { window?: unknown }).window = {
      localStorage: {
        getItem: (k: string) => store.get(k) ?? null,
        setItem: (k: string, v: string) => {
          store.set(k, v);
        },
      },
    };

    expect(loadCardVote("2026-12-06", "c1", "card")).toBeNull();
    saveCardVote("2026-12-06", "c1", "card", "up");
    expect(loadCardVote("2026-12-06", "c1", "card")).toBe("up");
    expect(loadCardVote("2026-12-06", "c1", "roast")).toBeNull();
  });

  it("posts aggregate vote to /api/guess/rate with exact fields", async () => {
    const calls: { url: string; init: RequestInit }[] = [];
    globalThis.fetch = (async (url: string, init?: RequestInit) => {
      calls.push({ url, init: init ?? {} });
      return new Response(JSON.stringify({ status: "recorded" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }) as typeof fetch;

    await submitCardRating({
      day: "2026-12-06",
      cardId: "w_h_chance1",
      target: "roast",
      vote: "down",
    });

    expect(calls).toHaveLength(1);
    expect(calls[0].url.endsWith("/api/guess/rate")).toBe(true);
    expect(calls[0].init.method).toBe("POST");
    expect(JSON.parse(String(calls[0].init.body))).toEqual({
      day: "2026-12-06",
      card_id: "w_h_chance1",
      target: "roast",
      vote: "down",
    });
  });

  it("renders light-mode card and roast thumb controls on ChanceGame reveal", () => {
    const src = fs.readFileSync(
      path.join(process.cwd(), "app/guess/ChanceGame.tsx"),
      "utf-8",
    );
    expect(src).toContain('data-testid="card-rating-bar"');
    expect(src).toContain('data-testid="roast-rating-bar"');
    expect(src).toContain("rate-card-");
    expect(src).toContain("rate-roast-");
    expect(src).not.toMatch(/bg-gray-9|bg-slate-9|dark:/);
  });
});
