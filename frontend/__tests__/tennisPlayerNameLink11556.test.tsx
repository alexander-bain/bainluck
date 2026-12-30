import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import TeamNameLink from "@/components/TeamNameLink";
import EventPageHeadline199 from "@/components/event/EventPageHeadline199";
import { resolveEventPageHeadline199 } from "@/lib/eventPageHeadline199";
import type { EventDetailResponse } from "@/lib/types";

it("uses the same verified tour player page across tournaments", () => {
  for (const sportKey of ["tennis_atp_brussels", "tennis_atp_indian_wells"]) {
    const html = renderToStaticMarkup(
      <TeamNameLink name="Fils" sportKey={sportKey} teamSlug="atp-player-101" />
    );
    expect(html).toContain('href="/sport/tennis/atp/team/atp-player-101"');
    expect(html).toContain(">Fils<");
  }
});

it("leaves an unverified name or a doubles pair as text", () => {
  for (const teamSlug of [null, "fils", "doubles-team", "atp-player-0"]) {
    const html = renderToStaticMarkup(
      <TeamNameLink name="Fils" sportKey="tennis_atp" teamSlug={teamSlug} />
    );
    expect(html).toBe("<span>Fils</span>");
  }
});

it("on a match page, links the player the match is tied to and leaves the other name as text", () => {
  const event = {
    id: 21,
    sport: "tennis_atp_brookhaven",
    home_team: "Finch",
    away_team: "Orr",
    commence_time: "2020-01-16T20:00:00Z",
    status: "scheduled",
    home_score: null,
    away_score: null,
    home_team_data: { slug: "atp-player-101", primary_color: null, logo_small: null },
  } as unknown as EventDetailResponse;
  const model = resolveEventPageHeadline199({
    event,
    effectivelyLive: false,
    isLive: false,
    isFinished: false,
    isSuspended: false,
    venueVoided: false,
    venueSettledSentence: null,
    stoppageLabel: null,
    startClock: "clock",
    liveClockLabel: null,
    bestHomeScore: null,
    bestAwayScore: null,
    heroScorePairPresent: false,
    heroScoreIsStoppageFiller: false,
    projectedPairRaw: null,
    projectedPairAdmitted: false,
    homeProb: 0.62,
    servedAwayProb: 0.38,
    homePct: 62,
    servedAwayPct: 38,
    probSourceLabel: "Bain Luck Blend",
    tenthsOptIn: false,
    settledWinnerSide: null,
    nowMs: Date.parse("2020-01-16T12:00:00Z"),
  } as Parameters<typeof resolveEventPageHeadline199>[0]);
  const html = renderToStaticMarkup(
    <EventPageHeadline199 event={event} model={model} isPinned={false} pinDisabled={false} onPinToggle={() => {}} />
  );

  expect(html.match(/href="[^"]*\/team\/[^"]*"/g)).toEqual([
    'href="/sport/tennis/atp/team/atp-player-101"',
  ]);
  expect(html).toContain("Orr");
  // Only the name that opens something may look like it does.
  expect(html.match(/hover:underline/g)).toHaveLength(1);
});
