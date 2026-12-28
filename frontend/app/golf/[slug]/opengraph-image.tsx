import { ImageResponse } from "next/og";

import { UnfurlCard } from "@/components/og/UnfurlCard";

export const runtime = "edge";
export const alt = "Bain Luck live golf leaderboard";
export const size = { width: 1200, height: 630 };
export const contentType = "image/png";

function titleFromSlug(slug: string): string {
  return slug
    .split("-")
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

export default async function Image({
  params,
}: {
  params: Promise<{ slug: string }>;
}) {
  const { slug } = await params;
  const label = titleFromSlug(slug) || "Golf Tournament";

  return new ImageResponse(
    <UnfurlCard
      eyebrow="Golf"
      title={label}
      subtitle="Live leaderboard, cut line & win odds"
      rows={[]}
      note="Bain Luck live golf"
      accent="#006747"
    />,
    size,
  );
}
