import type { Metadata } from "next";

import { defaultShareCard } from "@/lib/shareCard";

const SPORTS_DESCRIPTION =
  "Live game probabilities across every major sport, each as one clear percentage. Follow how they change while the game is played.";

export const metadata: Metadata = {
  title: "Sports Odds",
  description: SPORTS_DESCRIPTION,
  alternates: { canonical: "/sports" },
  openGraph: {
    title: "Sports Odds — Bain Luck",
    description: SPORTS_DESCRIPTION,
    url: "/sports",
    // LAT-P278: explicit, not inherited. `/discover/stats` proved the
    // root card does not reliably reach a route that declares its own
    // `openGraph` — see `lib/shareCard.ts`.
    images: defaultShareCard(),
  },
  twitter: {
    card: "summary_large_image",
    title: "Sports Odds — Bain Luck",
    description: SPORTS_DESCRIPTION,
    images: defaultShareCard().map((c) => c.url),
  },
};

export default function SportsLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return <>{children}</>;
}
