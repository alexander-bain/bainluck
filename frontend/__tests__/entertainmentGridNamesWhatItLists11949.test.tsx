/** @jest-environment jsdom */

/**
 * #11949 ride-along — the Billboard grid lists songs, so its first column says "Song".
 * One grid draws both tabs and was headed "Movie" on both.
 *
 *   npx jest --testPathPatterns=entertainmentGridNamesWhatItLists11949
 */

import React, { act } from "react";
import { createRoot } from "react-dom/client";
import type { EntertainmentData, EntMarketRow, EntThresholdGroup } from "@/lib/api";

let payload: EntertainmentData;
jest.mock("swr", () => ({ __esModule: true, default: () => ({ data: payload, error: undefined }) }));
jest.mock("@/hooks", () => ({
  usePageTracking: () => undefined,
  useScrollDepth: () => undefined,
  useEngagementTime: () => undefined,
}));
jest.mock("@/lib/tmdb", () => ({
  hasTMDBToken: () => false,
  searchMovie: async () => null,
  posterUrl: (p: string) => p,
}));

import EntertainmentPage from "@/app/entertainment/page";

const watch: EntMarketRow = {
  q: "Which song tops the chart?", prob: 60, src: "kalshi", market_id: 1, external_id: "x", kind: "billboard",
  top_outcomes: [{ name: "Yes", prob: 60, delta_24h: 0 }], outcome_count: 1, volume_24h: 1,
  resolution_date: null, image_url: null, hook: null,
};
const grid = (title: string): EntThresholdGroup[] => [
  { title, image_url: null, thresholds: [{ label: "Above 8", prob: 78, market_id: 2 }, { label: "Above 12", prob: 32, market_id: 3 }] },
];

test("the Billboard grid is headed Song and the Rotten Tomatoes grid Movie", () => {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  payload = {
    total_markets: 2,
    updated_at: "2020-01-01T00:00:00Z",
    trending: [],
    themes: {
      music: {
        count: 1, side_markets: [], spotify_race: [], billboard_watch: [watch], album_drops: [], artist_streaming: [],
        billboard_groups: grid("Lantern Song"),
      },
      movies_tv: {
        count: 1, side_markets: [], rt_markets: [watch], box_office_groups: [], box_office: [], reality_tv: [],
        rt_groups: grid("Harbor Film"),
      },
      tech_culture: { count: 0, markets: [] },
    },
    cultural_moments: [],
  } as unknown as EntertainmentData;

  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  act(() => root.render(<EntertainmentPage />));
  const billboard = Array.from(host.querySelectorAll("#sec-music button")).find((b) => b.textContent === "Billboard");
  act(() => (billboard as HTMLButtonElement).click());

  const headings = Array.from(host.querySelectorAll(".heatmapWrap")).map(
    (wrap) => wrap.querySelector(".heatmapHeader")?.textContent,
  );
  expect(headings).toEqual(["Song", "Movie"]);

  act(() => root.unmount());
  host.remove();
});
