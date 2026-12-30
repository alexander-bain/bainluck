/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("next/link", () => {
  const { createElement } = jest.requireActual<typeof import("react")>("react");
  return {
    __esModule: true,
    default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) =>
      createElement("a", { href, ...rest }, children),
  };
});
jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => {}, replace: () => {}, prefetch: () => {} }),
}));
jest.mock("@/components/Analytics", () => ({
  useAnalyticsContext: () => ({ track: () => {} }),
}));
jest.mock("@/lib/analytics", () => ({ trackEvent: () => {} }));

import { FuturesCard } from "@/components/discover/FuturesCard";
import FeedCard from "@/components/FeedCard";
import { teamBarColor, teamLogoUrl } from "@/lib/discover/rankedRowArt";
import type { FeedFuturesData, FeedItem } from "@/lib/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const LOGOS = "https://logos.example.com/";

function logo(file: string, accent_color: string) {
  return { url: LOGOS + file, kind: "team_logo", detail: "ABC", accent_color };
}

/** Four made-up teams: a colour, a colour too pale to see on white, none, and no logo. */
const TEAM_ROWS = [
  { label: "Harbor City Gulls", probability: 0.41, movement: null, art: logo("gulls.png", "#0A5C8F") },
  { label: "Lakeside Comets", probability: 0.29, movement: null, art: logo("comets.png", "#FFE97F") },
  { label: "Northfield Owls", probability: 0.18, movement: null, art: logo("owls.png", "") },
  { label: "Saltmarsh Herons", probability: 0.12, movement: null },
];

function card(rows: { label: string; probability: number }[], extra: object = {}): FeedFuturesData {
  return {
    id: 13776,
    name: "Coastal Division winner",
    sport: null,
    sport_name: "Hockey",
    llm_sport_category: "hockey",
    source: "kalshi",
    source_count: 1,
    market_tier: 1,
    status: "open",
    resolution_date: null,
    top_outcomes: rows.map((r, id) => ({ id, name: r.label, probability: r.probability })),
    outcome_count: 4,
    discover_card: {
      suggested_format: "outcome_distribution",
      distribution_outcomes: rows,
      remaining_outcome_count: 0,
      field_is_a_race: true,
    },
    ...extra,
  } as unknown as FeedFuturesData;
}

function item(data: FeedFuturesData): FeedItem {
  return { type: "futures", data, score: 90, reason: "", headline: data.name } as FeedItem;
}

const SURFACES = [
  {
    surface: "Discover",
    testId: "distribution-row-team-logo",
    view: (data: FeedFuturesData) => (
      <FuturesCard item={item(data)} data={data} liked={false} setLiked={() => {}} trending={false} />
    ),
  },
  {
    surface: "Sports and category pages",
    testId: "feed-board-row-team-logo",
    view: (data: FeedFuturesData) => <FeedCard item={item(data)} />,
  },
];

describe("#13776 / #14888: a ranked team row shows its logo and colour", () => {
  let host: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  });
  afterEach(() => {
    act(() => root.unmount());
    host.remove();
  });

  const draw = (view: React.ReactElement) => act(async () => root.render(view));
  const logos = (testId: string) =>
    Array.from(host.querySelectorAll<HTMLImageElement>(`[data-testid="${testId}"] img`));
  const initials = (testId: string) =>
    Array.from(host.querySelectorAll(`[data-testid="${testId}-initials"]`)).map((n) => n.textContent);
  /** The painted colour of each row's bar, "" where the bar keeps the card's own. */
  const bars = () =>
    Array.from(host.querySelectorAll<HTMLElement>("[style*='width']")).map((n) => n.style.backgroundColor);

  it.each(SURFACES)("$surface: logos, initials for a row without one, and the team's colour", async ({ testId, view }) => {
    await draw(view(card(TEAM_ROWS)));
    expect(logos(testId).map((img) => img.getAttribute("src"))).toEqual([
      LOGOS + "gulls.png",
      LOGOS + "comets.png",
      LOGOS + "owls.png",
    ]);
    expect(initials(testId)).toEqual(["SH"]);
    // Only a colour a reader can see on a white card is painted.
    expect(bars()).toEqual(["rgb(10, 92, 143)", "", "", ""]);

    await act(async () => {
      logos(testId)[0].dispatchEvent(new Event("error"));
    });
    expect(logos(testId)).toHaveLength(2);
    expect(initials(testId)).toEqual(["HC", "SH"]);
  });

  it.each(SURFACES)("$surface: a board with no pictures looks as it did", async ({ testId, view }) => {
    await draw(view(card(TEAM_ROWS.map(({ label, probability, movement }) => ({ label, probability, movement })))));
    expect(host.textContent).toContain("Harbor City Gulls");
    expect(logos(testId)).toHaveLength(0);
    expect(initials(testId)).toEqual([]);
    expect(bars()).toEqual(["", "", "", ""]);
  });

  it("does not repeat a row's logo beside the title", async () => {
    const withHeader = (file: string) =>
      card(TEAM_ROWS, { image_url: LOGOS + file, image_presentation: "photo" });
    await draw(SURFACES[0].view(withHeader("gulls.png")));
    expect(host.querySelector('[data-testid="futures-subject-avatar"]')).toBeNull();
    await draw(SURFACES[0].view(withHeader("trophy.png")));
    expect(host.querySelector('[data-testid="futures-subject-avatar"]')).not.toBeNull();
  });

  it("draws only a secure logo served as one", () => {
    expect(teamLogoUrl(logo("gulls.png", "#0A5C8F"))).toBe(LOGOS + "gulls.png");
    expect(teamLogoUrl({ url: "http://logos.example.com/gulls.png", kind: "team_logo" })).toBeNull();
    expect(teamLogoUrl({ url: LOGOS + "gulls.png", kind: "tmdb_poster" })).toBeNull();
    expect(teamLogoUrl(null)).toBeNull();
    expect(teamBarColor({ kind: "team_logo", url: "", accent_color: "#0A5C8F" })).toBeUndefined();
  });
});
