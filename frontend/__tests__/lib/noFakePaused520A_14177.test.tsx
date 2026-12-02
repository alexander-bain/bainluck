/**
 * #14177 (Decision 520: A + Fable call 67) — Paused means paused; a silent game
 * never claims to be paused and sits under "Live Now" at most for its sport's
 * plausible length before filing with finished outcomes / leaving My Stuff's landing.
 */

import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

jest.mock("next/link", () => {
  return {
    __esModule: true,
    default: ({ href, children, ...props }: { href: string; children: React.ReactNode }) =>
      React.createElement("a", { href, ...props }, children),
  };
});

jest.mock("@/components/Analytics", () => ({
  useAnalyticsContext: () => ({ track: () => {} }),
}));

import {
  SPORT_MAX_DURATION_HOURS,
  eventSectionKey,
  isAgedOutWithoutResult,
  isSilentGameWithinLiveWindow,
  liveSectionTitle,
  silentGameMaxDurationMs,
  sourceStoppageMaxDurationMs,
} from "@/lib/eventState";
import {
  authorityDelayLabel,
  authorityPausedLabel,
  authoritySourceStoppageLabel,
  authorityStoppageLabel,
  formatLiveClockLabel,
} from "@/lib/gameTimeLabel";
import { feedEventSectionKey, groupFeedIntoSections } from "@/lib/feedSections";
import { buildLeagueSections, leagueSectionKey } from "@/lib/sports/leagueSections";
import { resolveEventPageHeadline199 } from "@/lib/eventPageHeadline199";
import { buildEventShareCopy } from "@/lib/eventShareMeta";
import EventCard from "@/components/EventCard";
import FeedCard from "@/components/FeedCard";
import { EventCard as DiscoverEventCard } from "@/components/discover/EventCard";
import type { Event, EventDetailResponse, FeedEventData, FeedItem } from "@/lib/types";

const REPO_ROOT = join(__dirname, "../../..");

function collectFiles(dir: string, exts: string[]): string[] {
  if (!existsSync(dir)) return [];
  const out: string[] = [];
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    const st = statSync(full);
    if (st.isDirectory()) {
      out.push(...collectFiles(full, exts));
    } else if (exts.some((e) => full.endsWith(e))) {
      out.push(full);
    }
  }
  return out;
}

function stripLineAndBlockComments(src: string): string {
  return src
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/(^|\s)\/\/.*$/gm, "$1");
}

describe("#14177 / 520: A — Cross-language duration parity & zero Live & Paused", () => {
  it("pins website & iOS sport max durations verbatim to backend/app/tasks/config.py:SPORT_MAX_DURATIONS", () => {
    const pyPath = join(REPO_ROOT, "backend/app/tasks/config.py");
    const pySrc = readFileSync(pyPath, "utf8");
    const pyMatch = /SPORT_MAX_DURATIONS\s*=\s*\{([\s\S]*?)\}/.exec(pySrc);
    expect(pyMatch).not.toBeNull();
    const pyEntries = Array.from(pyMatch![1].matchAll(/"([a-z]+)":\s*([0-9.]+)/g)).reduce(
      (acc, m) => ({ ...acc, [m[1]]: Number(m[2]) }),
      {} as Record<string, number>,
    );
    expect(Object.keys(pyEntries).sort()).toEqual(Object.keys(SPORT_MAX_DURATION_HOURS).sort());
    for (const [k, hours] of Object.entries(pyEntries)) {
      expect(SPORT_MAX_DURATION_HOURS[k]).toBe(hours);
    }

    const swiftPath = join(
      REPO_ROOT,
      "ios/Bain Luck/Bain Luck/Utilities/EventState.swift",
    );
    if (existsSync(swiftPath)) {
      const swiftSrc = readFileSync(swiftPath, "utf8");
      const swiftMatch =
        /static let sportMaxDurationHours:\s*\[String:\s*Double\]\s*=\s*\[([\s\S]*?)\]/.exec(
          swiftSrc,
        );
      expect(swiftMatch).not.toBeNull();
      const swiftEntries = Array.from(
        swiftMatch![1].matchAll(/"([a-z]+)":\s*([0-9.]+)/g),
      ).reduce((acc, m) => ({ ...acc, [m[1]]: Number(m[2]) }), {} as Record<string, number>);
      expect(swiftEntries).toEqual(pyEntries);
    }
  });

  it("removes 'Live & Paused' from all web and iOS runtime files", () => {
    const webFiles = [
      ...collectFiles(join(REPO_ROOT, "frontend/app"), [".ts", ".tsx"]),
      ...collectFiles(join(REPO_ROOT, "frontend/components"), [".ts", ".tsx"]),
      ...collectFiles(join(REPO_ROOT, "frontend/lib"), [".ts", ".tsx"]),
    ];
    const swiftFiles = [
      ...collectFiles(join(REPO_ROOT, "ios/Bain Luck/Bain Luck"), [".swift"]),
      ...collectFiles(join(REPO_ROOT, "ios/Bain Luck/BainLuckWidget"), [".swift"]),
    ];
    const hits: string[] = [];
    for (const file of [...webFiles, ...swiftFiles]) {
      const stripped = stripLineAndBlockComments(readFileSync(file, "utf8"));
      if (stripped.includes("Live & Paused") || stripped.includes("Live &amp; Paused")) {
        hits.push(file.slice(REPO_ROOT.length + 1));
      }
    }
    expect(hits).toEqual([]);
    expect(liveSectionTitle(false)).toBe("Live Now");
    expect(liveSectionTitle(true)).toBe("Live Now");
  });
});

describe("#14177 / call 67 — Allowlist for 'Paused' vs Delays/'Stumps' vs live periods", () => {
  it("maps the suspended/interrupted family case-insensitively and trimmed to 'Paused'", () => {
    for (const raw of [
      "Suspended",
      "  play suspended ",
      "SUSPENDED - WEATHER",
      "Suspended - Rain",
      "suspended - darkness",
      "Interrupted",
    ]) {
      expect(authorityPausedLabel(raw)).toBe("Paused");
      expect(authoritySourceStoppageLabel(raw)).toBe("Paused");
      expect(authorityStoppageLabel(raw)).toBeNull();
    }
  });

  it("keeps delays and 'Stumps' as their own canonical word, never 'Paused'", () => {
    expect(authorityDelayLabel("  rain delay ")).toBe("Rain Delay");
    expect(authorityDelayLabel("Weather Delay")).toBe("Weather Delay");
    expect(authorityDelayLabel("lightning delay")).toBe("Lightning Delay");
    expect(authorityDelayLabel("DELAYED")).toBe("Delayed");
    expect(authorityDelayLabel("stumps")).toBe("Stumps");

    expect(authorityPausedLabel("Rain Delay")).toBeNull();
    expect(authorityPausedLabel("Stumps")).toBeNull();
    expect(authoritySourceStoppageLabel("Rain Delay")).toBe("Rain Delay");
    expect(authoritySourceStoppageLabel("Stumps")).toBe("Stumps");
    expect(formatLiveClockLabel("rain delay", "0:00")).toBe("Rain Delay");
    expect(formatLiveClockLabel("stumps", "0:00")).toBe("Stumps");
  });

  it("keeps 'Postponed'/'Canceled' in authorityStoppageLabel and never triggers on live periods", () => {
    expect(authorityStoppageLabel("Postponed")).toBe("Postponed");
    expect(authorityStoppageLabel("Cancelled")).toBe("Canceled");
    expect(authoritySourceStoppageLabel("Postponed")).toBeNull();

    for (const period of ["2nd Half", "Top 5th", "Q3", "10:00 - 1st Quarter", "2nd Set", "Halftime"]) {
      expect(authorityPausedLabel(period)).toBeNull();
      expect(authorityDelayLabel(period)).toBeNull();
      expect(authoritySourceStoppageLabel(period)).toBeNull();
    }
  });
});

describe("#14177 / Rules 3 & 5 — Silent sport lengths vs source-reported stoppage bounds", () => {
  const H = 3_600_000;
  const START = "2026-12-01T12:00:00Z";
  const startMs = Date.parse(START);

  it("cuts off silent games on BOTH sides of SPORT_MAX_DURATIONS + keeps 132h cricket Test / 108h golf", () => {
    expect(silentGameMaxDurationMs("basketball_ncaab")).toBe(3.5 * H);
    expect(silentGameMaxDurationMs("soccer_other")).toBe(4.0 * H);
    expect(silentGameMaxDurationMs("mma_mixed_martial_arts")).toBe(4.0 * H);
    expect(silentGameMaxDurationMs("americanfootball_nfl")).toBe(4.5 * H);
    expect(silentGameMaxDurationMs("baseball_mlb")).toBe(5.0 * H);
    expect(silentGameMaxDurationMs("tennis_atp_us_open")).toBe(6.0 * H);
    expect(silentGameMaxDurationMs("cricket_test_match")).toBe(132 * H);
    expect(silentGameMaxDurationMs("golf_pga")).toBe(108 * H);

    // Basketball silent: 3.4h stays live, 3.6h ages out to finished
    expect(
      eventSectionKey("suspended", START, startMs + 3.4 * H, { sport: "basketball_nba" }),
    ).toBe("live");
    expect(
      eventSectionKey("suspended", START, startMs + 3.6 * H, { sport: "basketball_nba" }),
    ).toBe("finished");

    // Tennis silent: 5.9h stays live, 6.1h ages out; with source stoppage stays to 30h (#14134 / Rule 5)
    expect(sourceStoppageMaxDurationMs("tennis_atp_us_open")).toBe(30 * H);
    expect(
      eventSectionKey("suspended", START, startMs + 6.5 * H, { sport: "tennis_atp_us_open" }),
    ).toBe("finished");
    expect(
      eventSectionKey("suspended", START, startMs + 6.5 * H, {
        sport: "tennis_atp_us_open",
        source_stoppage: "Paused",
      }),
    ).toBe("live");
    expect(
      eventSectionKey("suspended", START, startMs + 30.5 * H, {
        sport: "tennis_atp_us_open",
        source_stoppage: "Paused",
      }),
    ).toBe("finished");

    // Cricket ODI: silent ages out after 4h; source-reported stoppage keeps 12h (#14134 / Rule 5)
    expect(sourceStoppageMaxDurationMs("cricket_odi")).toBe(12 * H);
    expect(isAgedOutWithoutResult("suspended", START, "cricket_odi", startMs + 10 * H)).toBe(true);
    expect(
      isAgedOutWithoutResult("suspended", START, "cricket_odi", startMs + 10 * H, {
        sourceStoppage: "Rain Delay",
      }),
    ).toBe(false);
  });

  it("places silent inside sport length under Live Now with matching count, and past length under Finished/Just Happened", () => {
    const inside = {
      type: "event" as const,
      score: 50,
      data: {
        id: 7001,
        sport: "tennis_atp_french_open",
        home_team: "Player A",
        away_team: "Player B",
        commence_time: new Date(startMs + 2 * H).toISOString(),
        status: "suspended",
        home_score: null,
        away_score: null,
      },
    } as unknown as FeedItem;
    const past = {
      type: "event" as const,
      score: 50,
      data: {
        id: 7002,
        sport: "basketball_wncaab",
        home_team: "Team C",
        away_team: "Team D",
        commence_time: new Date(startMs - 5 * H).toISOString(),
        status: "suspended",
        home_score: null,
        away_score: null,
      },
    } as unknown as FeedItem;

    const now = startMs + 4 * H; // inside=2h old (<6h), past=9h old (>3.5h)
    expect(feedEventSectionKey(inside.data as FeedEventData, now)).toBe("live");
    expect(feedEventSectionKey(past.data as FeedEventData, now)).toBe("finished");

    const sections = groupFeedIntoSections([inside, past], now);
    const live = sections.find((s) => s.key === "live")!;
    const finished = sections.find((s) => s.key === "finished")!;
    expect(live.title).toBe("Live Now");
    expect(live.count).toBe(live.items.length);
    expect(live.items.map((i) => (i.data as FeedEventData).id)).toEqual([7001]);
    expect(finished.items.map((i) => (i.data as FeedEventData).id)).toEqual([7002]);

    const league = buildLeagueSections([inside.data as unknown as Event, past.data as unknown as Event], now);
    expect(league.find((s) => s.key === "live")?.title).toBe("Live Now");
    expect(league.find((s) => s.key === "live")?.events.map((e) => e.id)).toEqual([7001]);
    expect(league.find((s) => s.key === "finished")?.events.map((e) => e.id)).toEqual([7002]);
    expect(leagueSectionKey(inside.data as unknown as Event, now)).toBe("live");
  });
});

describe("#14177 — Web cards & event headline never fabricate 'Paused' on silent rows", () => {
  const prevFlag = process.env.NEXT_PUBLIC_GAME_CARD_183A;
  beforeAll(() => {
    process.env.NEXT_PUBLIC_GAME_CARD_183A = "false";
  });
  afterAll(() => {
    if (prevFlag === undefined) delete process.env.NEXT_PUBLIC_GAME_CARD_183A;
    else process.env.NEXT_PUBLIC_GAME_CARD_183A = prevFlag;
  });

  function makeEvent(overrides: Record<string, unknown>): FeedEventData {
    return {
      id: 8801,
      external_id: "x8801",
      sport: "mma_mixed_martial_arts",
      sport_name: "MMA",
      home_team: "Fighter Alpha",
      away_team: "Fighter Beta",
      commence_time: new Date(Date.now() - 60 * 60 * 1000).toISOString(),
      status: "suspended",
      home_score: null,
      away_score: null,
      current_odds: {
        home_probability: 0.62,
        away_probability: 0.38,
      },
      ...overrides,
    } as unknown as FeedEventData;
  }

  it("draws a silent game inside sport length like live with probability, LIVE chip, no score, and never 'Paused'", () => {
    const inside = makeEvent({});
    expect(isSilentGameWithinLiveWindow(inside.status, inside.commence_time, inside.sport)).toBe(true);

    const feedHtml = renderToStaticMarkup(
      React.createElement(FeedCard, {
        item: { type: "event", score: 50, data: inside } as unknown as FeedItem,
      }),
    );
    expect(feedHtml).toContain("LIVE");
    expect(feedHtml).toContain("62%");
    expect(feedHtml).not.toContain("Paused");
    expect(feedHtml).not.toContain("No result reported");
    expect(feedHtml).not.toContain("feed-card-live-score");

    const leagueHtml = renderToStaticMarkup(
      React.createElement(EventCard, { event: inside as unknown as Event }),
    );
    expect(leagueHtml).toContain("LIVE");
    expect(leagueHtml).toContain("62");
    expect(leagueHtml).not.toContain("Paused");
    expect(leagueHtml).not.toContain("No result reported");

    const discoverHtml = renderToStaticMarkup(
      React.createElement(DiscoverEventCard, {
        item: { type: "event", score: 50, data: inside } as unknown as FeedItem,
        data: inside,
        liked: false,
        setLiked: () => {},
        trending: false,
      }),
    );
    expect(discoverHtml).toContain("LIVE");
    expect(discoverHtml).toContain("62%");
    expect(discoverHtml).not.toContain("Paused");
    expect(discoverHtml).not.toContain("No result reported");

    const headline = resolveEventPageHeadline199({
      event: inside as unknown as EventDetailResponse,
      effectivelyLive: false,
      isLive: false,
      isFinished: false,
      isSuspended: false,
      venueVoided: false,
      venueSettledSentence: null,
      stoppageLabel: null,
      sourceStoppageLabel: null,
      silentWithinLive: true,
      startClock: "clock",
      liveClockLabel: null,
      bestHomeScore: 1,
      bestAwayScore: 0,
      heroScorePairPresent: true,
      heroScoreIsStoppageFiller: false,
      projectedPairRaw: null,
      projectedPairAdmitted: false,
      homeProb: 0.62,
      servedAwayProb: 0.38,
      homePct: 62,
      servedAwayPct: 38,
      probSourceLabel: "Market blend",
      tenthsOptIn: false,
      settledWinnerSide: null,
    });
    expect(headline.phase).toBe("during");
    expect(headline.liveBadgeText).toBe("LIVE");
    expect(headline.plainMetaText).toBeNull();
    expect(JSON.stringify(headline)).not.toContain("Paused");
    expect(JSON.stringify(headline)).not.toContain("Suspended");
  });

  it("prints 'No result reported' past sport length and prints 'Paused'/'Rain Delay' only when source reports it", () => {
    const pastSilent = makeEvent({
      commence_time: new Date(Date.now() - 8 * 3_600_000).toISOString(),
    });
    const pastFeedHtml = renderToStaticMarkup(
      React.createElement(FeedCard, {
        item: { type: "event", score: 50, data: pastSilent } as unknown as FeedItem,
      }),
    );
    expect(pastFeedHtml).toContain("No result reported");
    expect(pastFeedHtml).not.toContain("Paused");

    const sourcePaused = makeEvent({
      espn: { period: "Play Suspended" },
    });
    const pausedFeedHtml = renderToStaticMarkup(
      React.createElement(FeedCard, {
        item: { type: "event", score: 50, data: sourcePaused } as unknown as FeedItem,
      }),
    );
    expect(pausedFeedHtml).toContain("Paused");

    const rainDelayLive = makeEvent({
      status: "live",
      espn: { period: "Rain Delay" },
    });
    const delayHtml = renderToStaticMarkup(
      React.createElement(FeedCard, {
        item: { type: "event", score: 50, data: rainDelayLive } as unknown as FeedItem,
      }),
    );
    expect(delayHtml).toContain("Rain Delay");
    expect(delayHtml).not.toContain(">Paused<");

    const sharePaused = buildEventShareCopy(sourcePaused as unknown as EventDetailResponse);
    expect(sharePaused.title).toContain("Paused");
    const shareSilentPast = buildEventShareCopy(pastSilent as unknown as EventDetailResponse);
    expect(shareSilentPast.title).toContain("No result reported");
    expect(shareSilentPast.title).not.toContain("Paused");
  });
});
