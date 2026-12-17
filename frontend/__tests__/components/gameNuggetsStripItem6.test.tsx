/**
 * @jest-environment jsdom
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import React, { act, useEffect } from "react";
import { createRoot } from "react-dom/client";
import GameNuggetsStrip13511 from "@/components/event/GameNuggetsStrip13511";
import { useOwnerNuggetsPreview } from "@/hooks/useOwnerNuggetsPreview";
import type { EventNuggetsResponse } from "@/lib/api";
import { probeAdminAccount } from "@/lib/adminAccountSession";
import { ALL_MARKETS_ANCHOR_ID } from "@/lib/eventHighlightsPreview";
import {
  NUGGET_SECTION_IDS,
  OWNER_NUGGETS_STORAGE_SLOT,
  formatNuggetMovement,
  hasRequestedOwnerNuggetsPreview,
  openNuggetTargetSection,
  readOwnerNuggetsPreference,
  resolveOwnerNuggetsAuthorization,
  resolveOwnerNuggetsViewState,
  scheduleNuggetSectionJump,
  visibleEverythingMapEntries,
  writeOwnerNuggetsPreference,
} from "@/lib/event/ownerNuggetsSwitch";
import type { GameNuggetItem } from "@/lib/ranking/gameNuggetsSession";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT =
  true;

function makeNugget(
  idx: number,
  overrides: Partial<GameNuggetItem> = {},
): GameNuggetItem {
  return {
    id: `n-${idx}`,
    position: idx,
    kind: "game_flow",
    kind_label: "Game flow",
    subject: {
      name: `Player ${idx}`,
      image_url: idx % 2 === 0 ? `https://example.com/${idx}.png` : null,
      image_kind: idx % 2 === 0 ? "headshot" : null,
    },
    claim: `Claim headline ${idx}`,
    probability: 0.54,
    percent: 54,
    change_points: null,
    change_since: null,
    pregame_percent: null,
    form: "duel_bar",
    rank_reason: "top active market",
    ...overrides,
  };
}

function makePayload(nuggets: GameNuggetItem[]): EventNuggetsResponse {
  return {
    event_id: 15176004,
    home_team: "Cincinnati Bengals",
    away_team: "New Orleans Saints",
    sport: "americanfootball_nfl",
    sport_name: "NFL",
    status: "scheduled",
    commence_time: "2026-11-29T18:00:00Z",
    nuggets,
    first_eight_kinds: 5,
    everything_map: [
      {
        kind: "game_flow",
        label: "Game flow",
        count: 2,
        target_section: "totals-spreads",
      },
      {
        kind: "players",
        label: "Players",
        count: 33,
        target_section: "player-props",
      },
      {
        kind: "teams",
        label: "Teams",
        count: 4,
        target_section: "team-totals",
      },
      {
        kind: "moments",
        label: "Moments",
        count: 0,
        target_section: "period-markets",
      },
      {
        kind: "stakes",
        label: "Stakes",
        count: 17,
        target_section: "related-futures",
      },
      {
        kind: "oddities",
        label: "Oddities",
        count: 53,
        target_section: "other-markets",
      },
    ],
  };
}

function makeMemoryStorage(initial: Record<string, string> = {}) {
  const store = new Map<string, string>(Object.entries(initial));
  return {
    store,
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => {
      store.set(k, v);
    },
  };
}

async function flushMicrotasks() {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
  });
}

describe("Item 6 — owner-only ranked strip of 8 & Everything on this game (#13511)", () => {
  it("16-row truth table for resolveOwnerNuggetsViewState never hides lists for non-owners or unpopulated strips", () => {
    const bools = [false, true];
    for (const isOwner of bools) {
      for (const switchOn of bools) {
        for (const listsOpen of bools) {
          for (const hasHighlights of bools) {
            const view = resolveOwnerNuggetsViewState({
              isOwner,
              switchOn,
              listsOpen,
              hasHighlights,
            });
            if (!isOwner) {
              expect(view).toEqual({
                showSwitch: false,
                shouldFetch: false,
                showStrip: false,
                showLists: true,
              });
            } else {
              const expectedActive = switchOn;
              const expectedLists =
                !(expectedActive && hasHighlights) || listsOpen;
              expect(view).toEqual({
                showSwitch: true,
                shouldFetch: expectedActive,
                showStrip: expectedActive,
                showLists: expectedLists,
              });
            }
          }
        }
      }
    }
  });

  it("only asks /api/admin/whoami when ?nuggets=1/0 or stored slot is present and believes only authorized === true", async () => {
    const emptyStorage = makeMemoryStorage();
    const probeUnused = jest.fn(async () => ({ token: "should-not-run" }));
    expect(
      hasRequestedOwnerNuggetsPreview(emptyStorage, new URLSearchParams("")),
    ).toBe(false);
    await expect(
      resolveOwnerNuggetsAuthorization({
        storage: emptyStorage,
        searchParams: new URLSearchParams(""),
        probe: probeUnused,
      }),
    ).resolves.toBe(false);
    expect(probeUnused).not.toHaveBeenCalled();

    // Query parameter ?nuggets=0 / ?nuggets=1 or stored slot ("1" / "0") opts into probing
    expect(
      hasRequestedOwnerNuggetsPreview(emptyStorage, new URLSearchParams("nuggets=1")),
    ).toBe(true);
    expect(
      hasRequestedOwnerNuggetsPreview(emptyStorage, new URLSearchParams("nuggets=0")),
    ).toBe(true);
    expect(
      hasRequestedOwnerNuggetsPreview(
        makeMemoryStorage({ [OWNER_NUGGETS_STORAGE_SLOT]: "1" }),
        new URLSearchParams(""),
      ),
    ).toBe(true);
    expect(
      hasRequestedOwnerNuggetsPreview(
        makeMemoryStorage({ [OWNER_NUGGETS_STORAGE_SLOT]: "0" }),
        new URLSearchParams(""),
      ),
    ).toBe(true);

    // Preferences helper read/write
    expect(readOwnerNuggetsPreference(emptyStorage, new URLSearchParams(""))).toBe(
      false,
    );
    expect(
      readOwnerNuggetsPreference(emptyStorage, new URLSearchParams("nuggets=1")),
    ).toBe(true);
    writeOwnerNuggetsPreference(true, emptyStorage);
    expect(emptyStorage.store.get(OWNER_NUGGETS_STORAGE_SLOT)).toBe("1");
    expect(readOwnerNuggetsPreference(emptyStorage, new URLSearchParams(""))).toBe(
      true,
    );
    expect(
      readOwnerNuggetsPreference(emptyStorage, new URLSearchParams("nuggets=0")),
    ).toBe(false);

    // Non-owner / refused server answers get null -> false
    await expect(
      probeAdminAccount({
        hasStoredSession: () => true,
        getToken: async () => "user-token",
        whoami: async () => ({ authorized: false }),
      }),
    ).resolves.toBeNull();

    await expect(
      probeAdminAccount({
        hasStoredSession: () => true,
        getToken: async () => "user-token",
        whoami: async () => {
          throw new Error("403");
        },
      }),
    ).resolves.toBeNull();

    await expect(
      probeAdminAccount({
        hasStoredSession: () => true,
        getToken: async () => "owner-token",
        whoami: async () => ({
          authorized: true,
          email: "owner@bainluck.com",
        }),
      }),
    ).resolves.toEqual({
      token: "owner-token",
      email: "owner@bainluck.com",
    });
  });

  it("mounts useOwnerNuggetsPreview harness for regular user, non-owner with ?nuggets=1, and owner loading -> populated -> map open", async () => {
    function PreviewHarness({
      eventId,
      searchParams,
      storage,
      probe,
      hasHighlights,
      onApi,
    }: {
      eventId: number;
      searchParams: URLSearchParams;
      storage: ReturnType<typeof makeMemoryStorage>;
      probe: () => Promise<{ token: string } | null>;
      hasHighlights: boolean;
      onApi?: (api: ReturnType<typeof useOwnerNuggetsPreview>) => void;
    }) {
      const ctrl = useOwnerNuggetsPreview({
        eventId,
        searchParams,
        storage,
        probe,
      });
      useEffect(() => {
        onApi?.(ctrl);
      });
      const view = resolveOwnerNuggetsViewState({
        isOwner: ctrl.isOwner,
        switchOn: ctrl.switchOn,
        listsOpen: ctrl.listsOpen,
        hasHighlights,
      });
      return (
        <div>
          <div data-testid="should-fetch">{String(view.shouldFetch)}</div>
          {view.showSwitch && (
            <button
              type="button"
              data-testid="owner-nuggets-switch"
              onClick={ctrl.toggleSwitch}
            >
              {ctrl.switchOn ? "On" : "Off"}
            </button>
          )}
          {view.showStrip && (
            <div data-testid="game-nuggets-strip-13511">strip</div>
          )}
          {view.showLists && (
            <div data-testid="existing-lists">existing lists</div>
          )}
        </div>
      );
    }

    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);

    // 1. Regular signed-in reader: no ?nuggets, empty storage -> 0 probe calls, lists stay visible
    const probeRegular = jest.fn(async () => ({ token: "t" }));
    act(() => {
      root.render(
        <PreviewHarness
          eventId={15176004}
          searchParams={new URLSearchParams("")}
          storage={makeMemoryStorage()}
          probe={probeRegular}
          hasHighlights={true}
        />,
      );
    });
    await flushMicrotasks();
    expect(probeRegular).not.toHaveBeenCalled();
    expect(
      host.querySelector('[data-testid="owner-nuggets-switch"]'),
    ).toBeNull();
    expect(
      host.querySelector('[data-testid="game-nuggets-strip-13511"]'),
    ).toBeNull();
    expect(host.querySelector('[data-testid="existing-lists"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="should-fetch"]')?.textContent).toBe(
      "false",
    );

    // 2. Signed-in non-owner with ?nuggets=1 AND stored slot "1": probe rejects (null) -> no switch, no strip, lists visible
    const nonOwnerStorage = makeMemoryStorage({
      [OWNER_NUGGETS_STORAGE_SLOT]: "1",
    });
    const probeNonOwner = jest.fn(async () => null);
    act(() => {
      root.render(
        <PreviewHarness
          eventId={15176004}
          searchParams={new URLSearchParams("nuggets=1")}
          storage={nonOwnerStorage}
          probe={probeNonOwner}
          hasHighlights={true}
        />,
      );
    });
    await flushMicrotasks();
    expect(probeNonOwner).toHaveBeenCalledTimes(1);
    expect(
      host.querySelector('[data-testid="owner-nuggets-switch"]'),
    ).toBeNull();
    expect(
      host.querySelector('[data-testid="game-nuggets-strip-13511"]'),
    ).toBeNull();
    expect(host.querySelector('[data-testid="should-fetch"]')?.textContent).toBe(
      "false",
    );
    expect(host.querySelector('[data-testid="existing-lists"]')).not.toBeNull();

    // 3. Owner with ?nuggets=1: lists stay while loading/empty/failed (hasHighlights=false),
    // hide once highlights exist (hasHighlights=true), and reopen on openSection()
    const ownerStorage = makeMemoryStorage();
    const probeOwner = jest.fn(async () => ({ token: "owner-token" }));
    let latestCtrl: ReturnType<typeof useOwnerNuggetsPreview> | null = null;
    act(() => {
      root.render(
        <PreviewHarness
          eventId={15176004}
          searchParams={new URLSearchParams("nuggets=1")}
          storage={ownerStorage}
          probe={probeOwner}
          hasHighlights={false}
          onApi={(c) => {
            latestCtrl = c;
          }}
        />,
      );
    });
    await flushMicrotasks();
    expect(probeOwner).toHaveBeenCalledTimes(1);
    expect(ownerStorage.store.get(OWNER_NUGGETS_STORAGE_SLOT)).toBe("1");
    expect(
      host.querySelector('[data-testid="owner-nuggets-switch"]')?.textContent,
    ).toBe("On");
    expect(
      host.querySelector('[data-testid="game-nuggets-strip-13511"]'),
    ).not.toBeNull();
    expect(host.querySelector('[data-testid="should-fetch"]')?.textContent).toBe(
      "true",
    );
    expect(host.querySelector('[data-testid="existing-lists"]')).not.toBeNull();

    act(() => {
      root.render(
        <PreviewHarness
          eventId={15176004}
          searchParams={new URLSearchParams("nuggets=1")}
          storage={ownerStorage}
          probe={probeOwner}
          hasHighlights={true}
          onApi={(c) => {
            latestCtrl = c;
          }}
        />,
      );
    });
    expect(host.querySelector('[data-testid="existing-lists"]')).toBeNull();

    act(() => {
      latestCtrl?.openSection("player-props");
    });
    expect(host.querySelector('[data-testid="existing-lists"]')).not.toBeNull();

    act(() => root.unmount());
    host.remove();
  });

  it("page.tsx delegates owner state to useOwnerNuggetsPreview and resolveOwnerNuggetsViewState", () => {
    const pageSrc = readFileSync(
      join(__dirname, "..", "..", "app", "events", "[id]", "page.tsx"),
      "utf8",
    );
    const hookSrc = readFileSync(
      join(__dirname, "..", "..", "hooks", "useOwnerNuggetsPreview.ts"),
      "utf8",
    );
    expect(hookSrc).toContain("probeAdminAccount");
    expect(hookSrc).toContain('"/api/admin/whoami"');
    expect(pageSrc).toContain("useOwnerNuggetsPreview");
    expect(pageSrc).toContain("resolveOwnerNuggetsViewState");
    expect(pageSrc).toContain("ownerNuggets.shouldFetch");
    expect(pageSrc).toContain("{nuggetsView.showSwitch && (");
    expect(pageSrc).toContain("{nuggetsView.showStrip && (");
    expect(pageSrc).toContain("{nuggetsView.showLists && (");
  });

  it("formats movement without repeating claim copy or using pts", () => {
    expect(
      formatNuggetMovement({
        claim: "55 or more points in 2Q, up 36 percentage points since pregame",
        change_points: 36,
        change_since: "pregame",
      }),
    ).toBeNull();
    expect(
      formatNuggetMovement({
        claim: "Jayden Daniels throws 3 or more passing touchdowns, up 7 percentage points in 24 hours",
        change_points: 7,
        change_since: "24h",
      }),
    ).toBeNull();
    expect(
      formatNuggetMovement({
        claim: "Cincinnati Bengals win the division",
        change_points: -1,
        change_since: "24h",
      }),
    ).toBe("-1 percentage point in 24h");
    expect(
      formatNuggetMovement({
        claim: "Milwaukee Bucks score 103 or more points",
        change_points: 19,
        change_since: "pregame",
      }),
    ).toBe("+19 percentage points since pregame");
  });

  it("renders all 5 forms (history without fake SVG line), omits Pregame when null, hides broken images, and separates error/empty/loading", () => {
    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);

    const twelveNuggets = [
      makeNugget(1, {
        kind: "stakes",
        kind_label: "Stakes",
        form: "history_line",
        claim: "Cincinnati Bengals win the division",
        probability: 0.8,
        percent: 80,
        change_points: -1,
        change_since: "24h",
        subject: {
          name: "Cincinnati Bengals",
          image_url: "https://example.com/cin.png",
          image_kind: "logo",
        },
      }),
      makeNugget(2, {
        kind: "moments",
        kind_label: "Moments",
        form: "pregame_vs_now",
        claim: "118 or more points in the first half, up 56 percentage points since pregame",
        probability: 0.94,
        percent: 94,
        pregame_percent: 38,
        change_points: 56,
        change_since: "pregame",
        subject: { name: "1H", image_url: null, image_kind: null },
      }),
      makeNugget(3, {
        kind: "game_flow",
        kind_label: "Game flow",
        form: "duel_bar",
        claim: "Cincinnati Bengals win by 10 or more",
        probability: 0.755,
        percent: 76,
      }),
      makeNugget(4, {
        kind: "players",
        kind_label: "Players",
        form: "faces_row",
        claim: "Ja'Marr Chase scores a touchdown",
        probability: 0.56,
        percent: 56,
        subject: {
          name: "Ja'Marr Chase",
          image_url: "https://example.com/chase.png",
          image_kind: "headshot",
        },
      }),
      makeNugget(5, {
        kind: "teams",
        kind_label: "Teams",
        form: "ladder",
        claim: "New Orleans Saints score 20 or more points",
        probability: 0.5,
        percent: 50,
      }),
      makeNugget(6, {
        form: "pregame_vs_now",
        claim: "Null pregame percentage test card",
        probability: 0.575,
        percent: 58,
        pregame_percent: null,
      }),
      makeNugget(7, {
        form: "history_line",
        claim: "Steady history 24h test card",
        probability: 0.42,
        percent: 42,
        change_points: 0,
        change_since: "24h",
      }),
      makeNugget(8, { form: "duel_bar", probability: 0.505, percent: 51 }),
      makeNugget(9, { claim: "Should not appear beyond 8" }),
      makeNugget(10, { claim: "Also omitted" }),
      makeNugget(11),
      makeNugget(12),
    ];

    const onOpen = jest.fn();
    const onToggleAll = jest.fn();

    act(() => {
      root.render(
        <GameNuggetsStrip13511
          data={makePayload(twelveNuggets)}
          onOpenSection={onOpen}
          fullListsOpen={false}
          onToggleFullLists={onToggleAll}
        />,
      );
    });

    const cards = host.querySelectorAll("article");
    expect(cards).toHaveLength(8);
    expect(host.textContent).not.toContain("Should not appear beyond 8");
    expect(host.textContent).not.toContain("Also omitted");
    expect(host.textContent?.toLowerCase()).not.toContain("question");
    expect(host.textContent).not.toMatch(/Kalshi|Polymarket|DraftKings/i);

    // History line: no fake SVG line, keeps movement text in header and steady text when flat
    expect(cards[0].getAttribute("data-nugget-form")).toBe("history_line");
    expect(cards[0].querySelectorAll("svg")).toHaveLength(0);
    expect(cards[0].textContent).toContain("-1 percentage point in 24h");
    expect(cards[0].textContent).not.toContain("24h trend");
    expect(cards[0].textContent).not.toContain("Steady");

    expect(cards[6].getAttribute("data-nugget-form")).toBe("history_line");
    expect(cards[6].querySelectorAll("svg")).toHaveLength(0);
    expect(cards[6].textContent).toContain("Steady in 24h");

    // Pregame vs Now with value vs null pregame_percent
    expect(cards[1].getAttribute("data-nugget-form")).toBe("pregame_vs_now");
    expect(cards[1].textContent).toContain("Pregame");
    expect(cards[1].textContent).toContain("38%");
    expect(cards[1].querySelectorAll("img")).toHaveLength(0);

    expect(cards[5].getAttribute("data-nugget-form")).toBe("pregame_vs_now");
    expect(cards[5].textContent).toContain("Now");
    expect(cards[5].textContent).not.toContain("Pregame");

    // Duel bar rounding + complement sum 100
    expect(cards[2].getAttribute("data-nugget-form")).toBe("duel_bar");
    expect(cards[2].textContent).toContain("Yes 76%");
    expect(cards[2].textContent).toContain("No 24%");
    expect(cards[2].textContent).not.toContain("No 25%");
    expect(cards[7].textContent).toContain("Yes 51%");
    expect(cards[7].textContent).toContain("No 49%");
    expect(cards[7].textContent).not.toContain("No 50%");

    // Broken image hides <img> instead of leaving a broken icon
    expect(cards[3].getAttribute("data-nugget-form")).toBe("faces_row");
    const faceImg = cards[3].querySelector("img");
    expect(faceImg).not.toBeNull();
    act(() => {
      faceImg!.dispatchEvent(new Event("error"));
    });
    expect(cards[3].querySelectorAll("img")).toHaveLength(0);

    expect(cards[4].getAttribute("data-nugget-form")).toBe("ladder");

    // "Everything on this game" hides 0-count Moments and opens existing sections on tap
    const mapBtns = host.querySelectorAll("[data-nugget-map-kind]");
    expect(mapBtns).toHaveLength(5);
    expect(
      host.querySelector('[data-nugget-map-kind="moments"]'),
    ).toBeNull();
    act(() => {
      (mapBtns[1] as HTMLButtonElement).click();
    });
    expect(onOpen).toHaveBeenCalledWith("player-props");

    const toggleAllBtn = host.querySelector(
      '[data-testid="nuggets-toggle-full-lists"]',
    ) as HTMLButtonElement;
    act(() => {
      toggleAllBtn.click();
    });
    expect(onToggleAll).toHaveBeenCalledTimes(1);

    // Steady since pregame + unknown form fallback to duel_bar with 0.575 -> Yes 58% / No 42%
    act(() => {
      root.render(
        <GameNuggetsStrip13511
          data={makePayload([
            makeNugget(1, {
              form: "history_line",
              claim: "Steady pregame test card",
              change_points: 0,
              change_since: "pregame",
            }),
            makeNugget(2, {
              form: "unknown_future_form",
              claim: "Fallback form card",
              probability: 0.575,
              percent: 58,
            }),
          ])}
          onOpenSection={onOpen}
          fullListsOpen={true}
          onToggleFullLists={onToggleAll}
        />,
      );
    });
    const secondCards = host.querySelectorAll("article");
    expect(secondCards).toHaveLength(2);
    expect(secondCards[0].textContent).toContain("Steady since pregame");
    expect(secondCards[1].getAttribute("data-nugget-form")).toBe("duel_bar");
    expect(secondCards[1].textContent).toContain("Yes 58%");
    expect(secondCards[1].textContent).toContain("No 42%");
    expect(secondCards[1].textContent).not.toContain("Yes 57%");
    expect(host.textContent).toContain("Hide full lists");

    // Error state shows failure message (distinct from empty) & hides list toggle
    act(() => {
      root.render(
        <GameNuggetsStrip13511
          error={new Error("500")}
          isLoading={false}
          onOpenSection={onOpen}
          fullListsOpen={false}
          onToggleFullLists={onToggleAll}
        />,
      );
    });
    const errRetry = jest.fn();
    act(() => {
      root.render(
        <GameNuggetsStrip13511
          error={new Error("network failed")}
          onRetry={errRetry}
          isLoading={false}
          onOpenSection={onOpen}
          fullListsOpen={false}
          onToggleFullLists={onToggleAll}
        />,
      );
    });
    expect(
      host.querySelector('[data-testid="game-nuggets-error"]')?.textContent,
    ).toContain("Highlights could not be loaded right now.");
    expect(host.querySelector('[data-testid="game-nuggets-empty"]')).toBeNull();
    expect(host.textContent).not.toContain(
      "No ranked highlights ready for this game yet.",
    );
    const retryBtn = host.querySelector('[data-testid="game-nuggets-error"] button');
    expect(retryBtn?.textContent).toContain("Try again");
    act(() => {
      retryBtn?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(errRetry).toHaveBeenCalledTimes(1);
    expect(
      host.querySelector('[data-testid="nuggets-toggle-full-lists"]'),
    ).toBeNull();

    // Empty state (no error) shows empty message
    act(() => {
      root.render(
        <GameNuggetsStrip13511
          data={makePayload([])}
          error={null}
          isLoading={false}
          onOpenSection={onOpen}
          fullListsOpen={false}
          onToggleFullLists={onToggleAll}
        />,
      );
    });
    expect(
      host.querySelector('[data-testid="game-nuggets-empty"]')?.textContent,
    ).toContain("No ranked highlights ready for this game yet.");
    expect(host.textContent).not.toContain(
      "Highlights could not be loaded right now.",
    );
    expect(
      host.querySelector('[data-testid="nuggets-toggle-full-lists"]'),
    ).toBeNull();

    // Loading state renders skeleton and not empty box
    act(() => {
      root.render(
        <GameNuggetsStrip13511
          isLoading={true}
          onOpenSection={onOpen}
          fullListsOpen={false}
          onToggleFullLists={onToggleAll}
        />,
      );
    });
    expect(
      host.querySelector('[data-testid="game-nuggets-loading"]'),
    ).not.toBeNull();
    expect(
      host.querySelector('[data-testid="game-nuggets-empty"]'),
    ).toBeNull();

    act(() => root.unmount());
    host.remove();
  });

  it("visibleEverythingMapEntries filters zero counts and scheduleNuggetSectionJump waits for lazy chunk before opening details", () => {
    expect(
      visibleEverythingMapEntries([
        { kind: "game_flow", label: "Game flow", count: 0, target_section: "totals-spreads" },
        { kind: "teams", label: "Teams", count: 4, target_section: "team-totals" },
      ]),
    ).toEqual([
      { kind: "teams", label: "Teams", count: 4, target_section: "team-totals" },
    ]);

    const wrap = document.createElement("div");
    wrap.id = NUGGET_SECTION_IDS["period-markets"];
    wrap.scrollIntoView = jest.fn();
    document.body.appendChild(wrap);

    const allMarkets = document.createElement("div");
    allMarkets.id = ALL_MARKETS_ANCHOR_ID;
    allMarkets.scrollIntoView = jest.fn();
    document.body.appendChild(allMarkets);

    // While dynamic child chunk has not yet mounted <details>, requireReady returns false
    expect(
      openNuggetTargetSection("period-markets", document, { requireReady: true }),
    ).toBe(false);

    jest.useFakeTimers();
    let cancelJump: (() => void) | null = null;
    try {
      const onComplete = jest.fn();
      cancelJump = scheduleNuggetSectionJump({
        targetSection: "period-markets",
        doc: document,
        onComplete,
        intervalMs: 50,
        maxAttempts: 10,
      });

      // Attempt 1 at 0ms finds empty wrapper -> does not complete or scroll yet
      jest.advanceTimersByTime(0);
      expect(onComplete).not.toHaveBeenCalled();
      expect(wrap.scrollIntoView).not.toHaveBeenCalled();

      // Still empty at 50ms -> still waiting
      jest.advanceTimersByTime(50);
      expect(onComplete).not.toHaveBeenCalled();

      // Dynamic chunk finishes mounting <details> + Period tab button
      const details = document.createElement("details");
      const periodBtn = document.createElement("button");
      periodBtn.textContent = "Periods";
      const onTabClick = jest.fn();
      periodBtn.addEventListener("click", onTabClick);
      details.appendChild(periodBtn);
      wrap.appendChild(details);

      jest.advanceTimersByTime(50);
      expect(details.open).toBe(true);
      expect(onTabClick).toHaveBeenCalledTimes(1);
      expect(wrap.scrollIntoView).toHaveBeenCalledTimes(1);
      expect(onComplete).toHaveBeenCalledTimes(1);

      // Missing section gracefully falls back to ALL_MARKETS_ANCHOR_ID
      expect(openNuggetTargetSection("related-futures", document)).toBe(true);
      expect(allMarkets.scrollIntoView).toHaveBeenCalled();
    } finally {
      cancelJump?.();
      jest.useRealTimers();
      wrap.remove();
      allMarkets.remove();
    }
  });
});
