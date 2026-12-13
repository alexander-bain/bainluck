/** @jest-environment jsdom */
import fs from "fs";
import path from "path";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import ReminderStoryAnswerCard from "@/components/ReminderStoryAnswerCard";
import GuessPage from "@/app/guess/GuessPageClient";
import { formatDayLabel } from "@/lib/guess/api";
import { GUESS_PACK } from "@/lib/guess/pack";
import type { GamePack } from "@/lib/guess/types";
import {
  normalizeStoryRoute,
  parseReminderStoryParams,
  resolveReminderSlotForRoute,
  type ReminderEditionResponse,
} from "@/lib/reminderEdition";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function mockJsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

async function waitForCondition(check: () => boolean, timeoutMs = 4000): Promise<void> {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    if (check()) return;
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });
  }
  throw new Error("Timed out waiting for condition");
}

const INVENTED_EDITION: ReminderEditionResponse = {
  day: "2024-11-15",
  slots: [
    {
      slot: "of1",
      kind: "leader",
      route: "/futures/990101",
      prompt_line: "The candidate with the best chance to win Harbor Ward was…",
      dated_answer: "Jordan Vale, 64%",
      observed_label: "Nov 15, 2024 at 6:10 p.m. PT",
    },
    {
      slot: "of2",
      kind: "move",
      route: "/futures/990102",
      prompt_line: "From Nov 8, 2024 to Nov 15, 2024, an 18-point rise in the Metro Cup went to…",
      dated_answer: "Silver Pines, 31% to 49% (18-point rise)",
      observed_label: "Nov 15, 2024 at 6:10 p.m. PT",
      move_from: { date_label: "Nov 8, 2024", percent: "31%" },
      move_to: { date_label: "Nov 15, 2024", percent: "49%" },
      move_points: 18,
      move_direction: "rose",
    },
    {
      slot: "of3",
      kind: "group",
      route: "/collections/invented-metro-leaders",
      prompt_line: "The first two regions on the Harbor Climate board were…",
      dated_answer: "Cedar Ridge 61%, Bayview North 39%",
      observed_label: "Nov 15, 2024 at 6:10 p.m. PT",
      rows: [
        { label: "Cedar Ridge", percent: "61%", market_id: 990201 },
        { label: "Bayview North", percent: "39%", market_id: 990202 },
      ],
    },
  ],
};

describe("#15245 Child F: Reminder story landing dated answers & /guess expiry notice", () => {
  const origFetch = globalThis.fetch;
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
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
    window.history.replaceState(null, "", "/");
  });

  it("parses only story slots of1/of2/of3 with YYYY-MM-DD and rejects fabricated or route-mismatched slots", () => {
    expect(parseReminderStoryParams("?c=of1&day=2024-11-15")).toEqual({
      slot: "of1",
      day: "2024-11-15",
    });
    expect(parseReminderStoryParams("?utm_campaign=of2&day=2024-11-15")).toEqual({
      slot: "of2",
      day: "2024-11-15",
    });
    expect(parseReminderStoryParams("?c=ofgame&day=2024-11-15")).toBeNull();
    expect(parseReminderStoryParams("?c=of9&day=2024-11-15")).toBeNull();
    expect(parseReminderStoryParams("?c=of1&day=20241115")).toBeNull();

    expect(normalizeStoryRoute("https://bainluck.com/futures/990101/?c=of1")).toBe("/futures/990101");

    expect(
      resolveReminderSlotForRoute(INVENTED_EDITION, {
        slot: "of1",
        day: "2024-11-15",
        pathname: "/futures/990101",
      })?.dated_answer,
    ).toBe("Jordan Vale, 64%");

    // Wrong route cannot show another card's answer.
    expect(
      resolveReminderSlotForRoute(INVENTED_EDITION, {
        slot: "of1",
        day: "2024-11-15",
        pathname: "/futures/990999",
      }),
    ).toBeNull();

    // Wrong day cannot show another day's answer.
    expect(
      resolveReminderSlotForRoute(INVENTED_EDITION, {
        slot: "of1",
        day: "2024-11-16",
        pathname: "/futures/990101",
      }),
    ).toBeNull();
  });

  it("shows the promised dated answer first above a reversed-lead market and renders nothing for a fabricated slot", async () => {
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/guess/reminder-edition/2024-11-15")) {
        return mockJsonResponse(200, INVENTED_EDITION);
      }
      return mockJsonResponse(404, {});
    }) as typeof fetch;

    await act(async () => {
      root?.render(
        <div>
          <ReminderStoryAnswerCard pathname="/futures/990101" searchOverride="?c=of1&day=2024-11-15" />
          <div data-testid="changing-card-below">Current leader: Rivera Park 71%</div>
        </div>,
      );
    });

    await waitForCondition(() => host.querySelector('[data-testid="reminder-story-answer"]') !== null);

    const card = host.querySelector('[data-testid="reminder-story-answer"]');
    const changing = host.querySelector('[data-testid="changing-card-below"]');
    expect(card?.textContent).toContain("From Pure Luck · Nov 15, 2024 at 6:10 p.m. PT");
    expect(card?.textContent).toContain("Jordan Vale, 64%");
    expect(card?.textContent).toContain("Current card below.");
    expect(card?.textContent).not.toContain("Saved reading from");
    const observedMatches = card?.textContent?.split("Nov 15, 2024 at 6:10 p.m. PT").length ?? 0;
    expect(observedMatches - 1).toBe(1);
    const cardEls = card ? [card, ...Array.from(card.querySelectorAll("*"))] : [];
    for (const el of cardEls) {
      expect(el.className).not.toContain("text-text-secondary");
      expect(el.className).not.toContain("text-text-muted");
    }
    expect(card && changing ? card.compareDocumentPosition(changing) & Node.DOCUMENT_POSITION_FOLLOWING : 0).toBeTruthy();

    // Fabricated slot (?c=of9) displays nothing at all.
    await act(async () => {
      root?.render(
        <ReminderStoryAnswerCard pathname="/futures/990101" searchOverride="?c=of9&day=2024-11-15" />,
      );
    });
    expect(host.querySelector('[data-testid="reminder-story-answer"]')).toBeNull();
  });

  it("shows both dates and percentages for moves, both sides for finished games, and promised rows for reordered collections", async () => {
    const moveAndGameEdition: ReminderEditionResponse = {
      day: "2024-11-15",
      slots: [
        INVENTED_EDITION.slots instanceof Array ? INVENTED_EDITION.slots[1] : undefined!,
        INVENTED_EDITION.slots instanceof Array ? INVENTED_EDITION.slots[2] : undefined!,
        {
          slot: "of1",
          kind: "game",
          route: "/events/880101",
          prompt_line: "The score in Northport vs Harbor City at 6:10 p.m. PT was…",
          dated_answer: "Northport Wolves 112, Harbor City Owls 104",
          observed_label: "Nov 15, 2024 at 6:10 p.m. PT",
          away: { name: "Northport Wolves", score: 112, percent: "58%" },
          home: { name: "Harbor City Owls", score: 104, percent: "42%" },
          draw_percent: "12%",
        },
      ],
    };

    await act(async () => {
      root?.render(
        <ReminderStoryAnswerCard
          pathname="/futures/990102"
          searchOverride="?c=of2&day=2024-11-15"
          initialEdition={moveAndGameEdition}
        />,
      );
    });
    expect(host.querySelector('[data-testid="reminder-move-readings"]')?.textContent).toContain(
      "Nov 8, 2024: 31% → Nov 15, 2024: 49%",
    );
    const moveCard = host.querySelector('[data-testid="reminder-story-answer"]')!;
    for (const el of [moveCard, ...Array.from(moveCard.querySelectorAll("*"))]) {
      expect(el.className).not.toContain("text-text-secondary");
      expect(el.className).not.toContain("text-text-muted");
    }

    await act(async () => {
      root?.render(
        <ReminderStoryAnswerCard
          pathname="/events/880101"
          searchOverride="?c=of1&day=2024-11-15"
          initialEdition={moveAndGameEdition}
        />,
      );
    });
    const sides = host.querySelector('[data-testid="reminder-game-sides"]')?.textContent ?? "";
    expect(sides).toContain("Northport Wolves");
    expect(sides).toContain("112");
    expect(sides).toContain("58%");
    expect(sides).toContain("Harbor City Owls");
    expect(sides).toContain("104");
    expect(sides).toContain("42%");
    const gameCard = host.querySelector('[data-testid="reminder-story-answer"]')!;
    expect(gameCard.textContent?.split("Nov 15, 2024 at 6:10 p.m. PT").length ?? 0).toBe(2);
    for (const el of [gameCard, ...Array.from(gameCard.querySelectorAll("*"))]) {
      expect(el.className).not.toContain("text-text-secondary");
      expect(el.className).not.toContain("text-text-muted");
    }

    await act(async () => {
      root?.render(
        <ReminderStoryAnswerCard
          pathname="/collections/invented-metro-leaders"
          searchOverride="?c=of3&day=2024-11-15"
          initialEdition={moveAndGameEdition}
        />,
      );
    });
    const rows = host.querySelectorAll('[data-testid="reminder-group-rows"] li');
    expect(rows).toHaveLength(2);
    expect(rows[0].textContent).toContain("Cedar Ridge");
    expect(rows[0].textContent).toContain("61%");
    expect(rows[1].textContent).toContain("Bayview North");
    expect(rows[1].textContent).toContain("39%");
  });

  it("mounts ReminderStoryAnswerCard above the changing hero/list on market, game, and collection routes", () => {
    const futuresSrc = fs.readFileSync(path.join(process.cwd(), "app/futures/[id]/page.tsx"), "utf8");
    const eventsSrc = fs.readFileSync(path.join(process.cwd(), "app/events/[id]/page.tsx"), "utf8");
    const collectionsSrc = fs.readFileSync(
      path.join(process.cwd(), "components/collections/CollectionHub.tsx"),
      "utf8",
    );

    expect(futuresSrc.indexOf("<ReminderStoryAnswerCard")).toBeGreaterThan(-1);
    expect(futuresSrc.indexOf("<ReminderStoryAnswerCard")).toBeLessThan(futuresSrc.indexOf("<FuturesHero"));

    expect(eventsSrc.indexOf("<ReminderStoryAnswerCard")).toBeGreaterThan(-1);
    expect(eventsSrc.indexOf("<ReminderStoryAnswerCard")).toBeLessThan(eventsSrc.indexOf("<EventPageHeadline199"));

    expect(collectionsSrc.indexOf("<ReminderStoryAnswerCard")).toBeGreaterThan(-1);
    expect(collectionsSrc.indexOf("<ReminderStoryAnswerCard")).toBeLessThan(
      collectionsSrc.indexOf("data-collection-header"),
    );
  });

  it("opens dated /guess?c=ofgame&day=2024-11-15 and names the opened game in the expiry notice when 404", async () => {
    const fallbackPack: GamePack = { ...GUESS_PACK, id: "2024-11-16", code: "p109" };
    window.history.replaceState(null, "", "/guess?c=ofgame&day=2024-11-01");

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/guess/today?day=2024-11-01")) {
        return mockJsonResponse(404, { detail: "Not found" });
      }
      if (url.includes("/api/guess/today")) {
        return mockJsonResponse(200, {
          day: "2024-11-16",
          is_today: true,
          pack: fallbackPack,
        });
      }
      return mockJsonResponse(200, {});
    }) as typeof fetch;

    await act(async () => {
      root?.render(<GuessPage />);
    });

    await waitForCondition(() => host.querySelector('[data-testid="expired-day-banner"]') !== null);

    const bannerText = host.querySelector('[data-testid="expired-day-banner"]')?.textContent ?? "";
    expect(bannerText).toContain("That day's cards and board are not available. Here are today's cards.");
    expect(bannerText).toContain(`Playing ${formatDayLabel("2024-11-16")} Oddly Fun.`);
  });
});
