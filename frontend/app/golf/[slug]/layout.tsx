import type { Metadata } from "next";

import { withSiteSuffix } from "@/lib/eventShareMeta";
import { selfCanonical } from "@/lib/routeMetadata";
import { buildShareUrl } from "@/lib/share";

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
  params: Promise<{ slug: string }>;
}): Promise<Metadata> {
  const { slug } = await params;
  const label = titleFromSlug(slug) || "Golf Tournament";
  const path = `/golf/${encodeURIComponent(slug)}`;
  const description = `Live ${label} golf leaderboard with score-to-par, thru-hole, cut line, multi-finish probabilities, and 1-hour win-probability swings.`;
  const socialTitle = withSiteSuffix(label);
  const image = buildShareUrl(`${path}/opengraph-image`);

  return {
    ...selfCanonical(`/golf/${slug}`),
    title: `${label} — Live Leaderboard & Win Odds | Bain Luck`,
    description,
    openGraph: {
      title: socialTitle,
      description,
      url: `/golf/${slug}`,
      siteName: "Bain Luck",
      type: "website",
      images: [{ url: image, alt: label, width: 1200, height: 630 }],
    },
    twitter: {
      card: "summary_large_image",
      title: socialTitle,
      description,
      images: [image],
    },
  };
}

export default function GolfSlugLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return <>{children}</>;
}
