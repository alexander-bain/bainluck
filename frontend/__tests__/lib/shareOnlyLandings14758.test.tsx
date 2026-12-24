/**
 * @jest-environment jsdom
 *
 * #14758: a visit that came from a shared link is counted as one, also when the
 * link itself carries no tags.
 *
 * My Stuff has handed out `/share/my-odds?teams=...` links without `utm_*` tags
 * for months. A link that was already sent cannot be changed, and nothing on the
 * site leads to that page except the share button, so the page itself says where
 * the visit came from.
 */

import fs from "fs";
import path from "path";
import React, { act } from "react";
import { createRoot } from "react-dom/client";

import {
  captureLandingCampaign,
  clearLandingCampaign,
  consumeLandingCampaign,
  SHARE_ONLY_LANDINGS,
} from "@/lib/analytics/landingCampaign";

jest.mock("@/hooks", () => ({
  usePageTracking: () => {},
  useScrollDepth: () => {},
  useEngagementTime: () => {},
}));
jest.mock("@/lib/analytics", () => ({ trackEvent: jest.fn() }));
jest.mock("@/lib/launchSurfaces", () => ({ CHALLENGE_SURFACES_ENABLED: true }));
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const FRONTEND_ROOT = path.join(__dirname, "../..");

function land(url: string, denied = false) {
  clearLandingCampaign();
  window.history.replaceState(null, "", url);
  captureLandingCampaign(denied);
  return consumeLandingCampaign();
}

function shareRoutes(dir = path.join(FRONTEND_ROOT, "app/share"), prefix = "/share"): string[] {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    if (entry.isDirectory()) return shareRoutes(path.join(dir, entry.name), `${prefix}/${entry.name}`);
    return entry.name === "page.tsx" ? [prefix] : [];
  });
}

describe("#14758: pages that only a shared link opens", () => {
  it("counts an untagged My Stuff link as a share from My Stuff", () => {
    expect(land("/share/my-odds?teams=11,12")).toEqual({
      campaign_source: "share",
      campaign_medium: "web",
      campaign_name: "my_stuff",
    });
    expect(land("/share/my-odds/?teams=11")).toMatchObject({ campaign_name: "my_stuff" });
  });

  it("leaves the tags of a tagged link alone", () => {
    expect(
      land("/share/my-odds?teams=11&utm_source=share&utm_medium=native&utm_campaign=menu"),
    ).toEqual({ campaign_source: "share", campaign_medium: "native", campaign_name: "menu" });
  });

  it("says nothing about any other untagged page, or after a No to analytics", () => {
    for (const url of ["/", "/discover", "/my-stuff", "/share", "/share/my-odds-extra", "/constructor"]) {
      expect(land(url)).toBeNull();
    }
    expect(land("/share/my-odds?teams=11", true)).toBeNull();
  });

  it("covers every page under app/share, and only pages that exist", () => {
    expect(shareRoutes().sort()).toEqual(Object.keys(SHARE_ONLY_LANDINGS).sort());
  });
});

describe("#14758: the prediction scorecard link goes through the shared builder", () => {
  it("copies a tagged link that still opens the reader's own scorecard", async () => {
    const written: string[] = [];
    Object.defineProperty(window.navigator, "clipboard", {
      configurable: true,
      value: { writeText: async (text: string) => void written.push(text) },
    });
    const stats = {
      total: 8,
      correct: 5,
      accuracy: 0.625,
      current_streak: 0,
      best_streak: 3,
      by_category: {},
      trend: [],
      badges: [],
      recent: [],
    };
    global.fetch = jest.fn(async () => ({ ok: true, json: async () => stats })) as unknown as typeof fetch;
    const { default: PredictionStatsPage } = await import("@/app/discover/stats/page");

    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    await act(async () => {
      root.render(<PredictionStatsPage />);
    });
    const share = Array.from(host.querySelectorAll("button")).find((b) => b.textContent === "Share");
    await act(async () => {
      share?.click();
    });

    const [, link] = written[0].split("\n");
    const url = new URL(link);
    expect(url.pathname).toBe("/discover/scorecard");
    expect(Object.fromEntries(url.searchParams)).toEqual({
      accuracy: "63",
      total: "8",
      correct: "5",
      streak: "0",
      best: "3",
      utm_source: "share",
      utm_medium: "web",
      utm_campaign: "page",
      content_type: "scorecard",
      item_id: "scorecard",
    });
    await act(async () => root.unmount());
  });
});
