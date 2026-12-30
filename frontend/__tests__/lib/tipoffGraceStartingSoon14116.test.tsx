/**
 * #14116 / Ruling 504: A — inside the 25m scheduled tipoff grace window, the
 * website's game page says "Starting soon" (matching the card and backend
 * `SCHEDULED_TIPOFF_GRACE`) instead of "Started", and suppresses the phantom
 * "Since Start" chart cut until play actually starts.
 */

import fs from "fs";
import path from "path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import OddsChart from "@/components/OddsChart";
import { resolveEventPageHeadline199 } from "@/lib/eventPageHeadline199";
import {
  hasNoReportedResult,
  isWithinScheduledTipoffGrace,
  SCHEDULED_TIPOFF_GRACE_MS,
  serverHeldPastKickoff,
  startBadgeLabel,
  UPCOMING_GRACE_MS,
} from "@/lib/eventState";
import type { EventDetailResponse } from "@/lib/types";

const { AnalyticsProvider } = require("@/components/Analytics");

const PY_SOURCE = path.join(
  __dirname,
  "..",
  "..",
  "..",
  "backend",
  "app",
  "utils",
  "sports_first_page_rails.py",
);

function backendTipoffGraceMinutes(): number {
  const source = fs.readFileSync(PY_SOURCE, "utf8");
  const m = source.match(
    /^SCHEDULED_TIPOFF_GRACE\s*=\s*timedelta\(minutes=([\d.]+)\)/m,
  );
  if (!m) {
    throw new Error(
      `could not find SCHEDULED_TIPOFF_GRACE = timedelta(minutes=N) in ${PY_SOURCE}`,
    );
  }
  return Number(m[1]);
}

const MINUTE = 60 * 1000;
const COMMENCE_ISO = "2027-04-10T23:00:00Z";
const COMMENCE_MS = Date.parse(COMMENCE_ISO);

describe("#14116 · 25m scheduled tipoff grace matches backend constant", () => {
  it("CONTROL: reads a positive number of minutes from shipped Python", () => {
    const mins = backendTipoffGraceMinutes();
    expect(Number.isFinite(mins)).toBe(true);
    expect(mins).toBeGreaterThan(0);
  });

  it("frontend SCHEDULED_TIPOFF_GRACE_MS matches backend SCHEDULED_TIPOFF_GRACE", () => {
    expect(SCHEDULED_TIPOFF_GRACE_MS).toBe(
      backendTipoffGraceMinutes() * 60 * 1000,
    );
  });

  it("CONTROL: comparison detects drift", () => {
    const drifted = backendTipoffGraceMinutes() + 1;
    expect(SCHEDULED_TIPOFF_GRACE_MS).not.toBe(drifted * 60 * 1000);
  });
});

describe("#14116 · game page says 'Starting soon' for 25m past listed start", () => {
  it("5 minutes past listed start: within grace and says 'Starting soon'", () => {
    const now = COMMENCE_MS + 5 * MINUTE;
    const within = isWithinScheduledTipoffGrace("scheduled", COMMENCE_ISO, now);
    expect(within).toBe(true);
    expect(startBadgeLabel(true, "", false, false, within)).toBe(
      "Starting soon",
    );
  });

  it("26 minutes past listed start: outside grace and says 'Started'", () => {
    const now = COMMENCE_MS + 26 * MINUTE;
    const within = isWithinScheduledTipoffGrace("scheduled", COMMENCE_ISO, now);
    expect(within).toBe(false);
    expect(startBadgeLabel(true, "", false, false, within)).toBe("Started");
  });

  it("live status or server hold is unaffected by tipoff grace", () => {
    const now = COMMENCE_MS + 5 * MINUTE;
    expect(isWithinScheduledTipoffGrace("live", COMMENCE_ISO, now)).toBe(false);
    expect(
      startBadgeLabel(true, "", true, false, true),
    ).toBe("Pregame");
  });

  it("past 2 hours untouched: hasNoReportedResult stays true", () => {
    const now = COMMENCE_MS + UPCOMING_GRACE_MS + MINUTE;
    expect(isWithinScheduledTipoffGrace("scheduled", COMMENCE_ISO, now)).toBe(
      false,
    );
    expect(hasNoReportedResult("scheduled", COMMENCE_ISO, now)).toBe(true);
  });

  it("hero headline prints 'Starting soon' at +5m and 'Started' at +26m", () => {
    const baseEvent = {
      id: 15356001,
      sport: "basketball_nba",
      status: "scheduled",
      home_team: "Boston Celtics",
      away_team: "New York Knicks",
      commence_time: COMMENCE_ISO,
    } as EventDetailResponse;

    const at5mNow = COMMENCE_MS + 5 * MINUTE;
    const label5m = startBadgeLabel(
      true,
      "",
      serverHeldPastKickoff("scheduled", COMMENCE_ISO, at5mNow),
      false,
      isWithinScheduledTipoffGrace("scheduled", COMMENCE_ISO, at5mNow),
    );
    const model5m = resolveEventPageHeadline199({
      event: baseEvent,
      effectivelyLive: false,
      isLive: false,
      isFinished: false,
      isSuspended: false,
      venueVoided: false,
      venueSettledSentence: null,
      stoppageLabel: null,
      startClock: "clock",
      pregameStateLabel: label5m,
      liveClockLabel: null,
      bestHomeScore: null,
      bestAwayScore: null,
      heroScorePairPresent: false,
      heroScoreIsStoppageFiller: false,
      projectedPairRaw: { home_score: 112, away_score: 108 },
      projectedPairAdmitted: true,
      homeProb: 0.62,
      servedAwayProb: 0.38,
      homePct: 62,
      servedAwayPct: 38,
      probSourceLabel: "Combined probability",
      tenthsOptIn: false,
      settledWinnerSide: null,
      nowMs: at5mNow,
    });
    expect(model5m.startTimeText).toBe("Starting soon");
    expect(model5m.plainMetaText).toContain("Starting soon");
    expect(model5m.plainMetaText).not.toContain("Started");

    const at26mNow = COMMENCE_MS + 26 * MINUTE;
    const label26m = startBadgeLabel(
      true,
      "",
      serverHeldPastKickoff("scheduled", COMMENCE_ISO, at26mNow),
      false,
      isWithinScheduledTipoffGrace("scheduled", COMMENCE_ISO, at26mNow),
    );
    const model26m = resolveEventPageHeadline199({
      event: baseEvent,
      effectivelyLive: false,
      isLive: false,
      isFinished: false,
      isSuspended: false,
      venueVoided: false,
      venueSettledSentence: null,
      stoppageLabel: null,
      startClock: "clock",
      pregameStateLabel: label26m,
      liveClockLabel: null,
      bestHomeScore: null,
      bestAwayScore: null,
      heroScorePairPresent: false,
      heroScoreIsStoppageFiller: false,
      projectedPairRaw: { home_score: 112, away_score: 108 },
      projectedPairAdmitted: true,
      homeProb: 0.62,
      servedAwayProb: 0.38,
      homePct: 62,
      servedAwayPct: 38,
      probSourceLabel: "Combined probability",
      tenthsOptIn: false,
      settledWinnerSide: null,
      nowMs: at26mNow,
    });
    expect(model26m.startTimeText).toBe("Started");
    expect(model26m.plainMetaText).toContain("Started");
    expect(model26m.plainMetaText).not.toContain("Starting soon");
  });

  it("chart hides 'Since Start' and start marker while inside 25m tipoff grace, and page.tsx wires it", () => {
    const html = renderToStaticMarkup(
      React.createElement(
        AnalyticsProvider,
        null,
        <OddsChart
          history={[]}
          homeTeam="Boston Celtics"
          awayTeam="New York Knicks"
          sportKey="basketball_nba"
          commenceTime={COMMENCE_ISO}
          commenceTimeIsKickoff={false}
          eventStatus="scheduled"
          winProbHistory={{}}
          externalTimeRange="all"
        />,
      ),
    );
    expect(html).not.toMatch(/>Since Start</);
    expect(html).not.toMatch(/data-start-marker="[^"]+"/);

    const pageSrc = fs.readFileSync(
      path.join(__dirname, "../../app/events/[id]/page.tsx"),
      "utf8",
    );
    expect(pageSrc).toMatch(/isWithinScheduledTipoffGrace\(/);
    expect(pageSrc).toMatch(/withinTipoffGrace/);
  });
});

function extractTopLevelCallArgs(source: string, fnName: string): string[] {
  const token = `${fnName}(`;
  const callIdx = source.indexOf(token);
  if (callIdx < 0) {
    throw new Error(`Could not find ${token} in page.tsx`);
  }
  let depth = 0;
  let start = callIdx + token.length;
  const args: string[] = [];
  for (let i = start; i < source.length; i++) {
    const ch = source[i];
    if (ch === "(" || ch === "[" || ch === "{") {
      depth += 1;
    } else if (ch === ")" || ch === "]" || ch === "}") {
      if (depth === 0 && ch === ")") {
        const tail = source.slice(start, i).trim();
        if (tail.length > 0) {
          args.push(tail);
        }
        return args;
      }
      depth -= 1;
    } else if (ch === "," && depth === 0) {
      args.push(source.slice(start, i).trim());
      start = i + 1;
    }
  }
  throw new Error(`Unterminated call to ${token}`);
}

describe("#14115 · planted-fault pins for #14127 website tipoff grace", () => {
  const pagePath = path.join(__dirname, "../../app/events/[id]/page.tsx");
  const pageSrc = fs.readFileSync(pagePath, "utf8");

  it("Fault 1: page.tsx passes withinTipoffGrace to the startBadgeLabel(...) call", () => {
    const args = extractTopLevelCallArgs(pageSrc, "startBadgeLabel");
    expect(args.length).toBeGreaterThanOrEqual(5);
    expect(args[4]).toBe("withinTipoffGrace");
  });

  it("Fault 2: page.tsx includes || withinTipoffGrace in commenceTimeIsKickoff", () => {
    const m = pageSrc.match(
      /const\s+commenceTimeIsKickoff\s*=\s*([\s\S]*?)\s*\?\s*false\s*:/,
    );
    expect(m).not.toBeNull();
    expect(m![1]).toMatch(/\|\|\s*withinTipoffGrace\b/);
  });

  it("Fault 3: elapsedMs <= SCHEDULED_TIPOFF_GRACE_MS stays true at the exact 25m boundary", () => {
    expect(
      isWithinScheduledTipoffGrace("scheduled", COMMENCE_ISO, COMMENCE_MS),
    ).toBe(true);
    expect(
      isWithinScheduledTipoffGrace(
        "scheduled",
        COMMENCE_ISO,
        COMMENCE_MS + SCHEDULED_TIPOFF_GRACE_MS,
      ),
    ).toBe(true);
    expect(
      isWithinScheduledTipoffGrace(
        "scheduled",
        COMMENCE_ISO,
        COMMENCE_MS + SCHEDULED_TIPOFF_GRACE_MS + 1,
      ),
    ).toBe(false);
    expect(
      isWithinScheduledTipoffGrace("scheduled", COMMENCE_ISO, COMMENCE_MS - 1),
    ).toBe(false);
  });
});
