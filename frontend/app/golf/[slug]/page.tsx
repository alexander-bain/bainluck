"use client";

import GolfLiveLeaderboardClient from "@/components/golf/GolfLiveLeaderboard";
import { useEngagementTime, usePageTracking, useScrollDepth } from "@/hooks";

export default function GolfLiveLeaderboardPage({
  params,
}: {
  params: { slug: string };
}) {
  usePageTracking({
    pageType: "golf_tournament",
    pageTitle: "Golf Live Leaderboard",
  });
  useScrollDepth({ pageType: "golf_tournament" });
  useEngagementTime({ pageType: "golf_tournament" });

  return <GolfLiveLeaderboardClient slug={params.slug} />;
}
