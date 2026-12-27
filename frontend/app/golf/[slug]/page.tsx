import type { Metadata } from "next";

import GolfLiveLeaderboardClient from "@/components/golf/GolfLiveLeaderboard";
import { selfCanonical } from "@/lib/routeMetadata";

function titleFromSlug(slug: string): string {
  return slug
    .split("-")
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

export async function generateMetadata({
  params,
}: {
  params: { slug: string };
}): Promise<Metadata> {
  const slug = params.slug;
  const label = titleFromSlug(slug) || "Golf Tournament";
  const base = selfCanonical(`/golf/${slug}`);
  return {
    ...base,
    title: `${label} — Live Leaderboard & Win Odds | Bain Luck`,
    description: `Live ${label} golf leaderboard with score-to-par, thru-hole, cut line, multi-finish probabilities, and 1-hour win-probability swings.`,
  };
}

export default function GolfLiveLeaderboardPage({
  params,
}: {
  params: { slug: string };
}) {
  return <GolfLiveLeaderboardClient slug={params.slug} />;
}
