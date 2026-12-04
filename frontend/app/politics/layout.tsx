import type { Metadata } from "next";

import { defaultShareCard } from "@/lib/shareCard";

const POLITICS_DESCRIPTION =
  "What's likely next in politics, each as one clear percentage: presidential races, control of Congress, policy and the Supreme Court.";

export const metadata: Metadata = {
  title: "Political Markets",
  description: POLITICS_DESCRIPTION,
  alternates: { canonical: "/politics" },
  openGraph: {
    title: "Political Markets — Bain Luck",
    description: POLITICS_DESCRIPTION,
    url: "/politics",
    // LAT-P278: explicit, not inherited. `/discover/stats` proved the
    // root card does not reliably reach a route that declares its own
    // `openGraph` — see `lib/shareCard.ts`.
    images: defaultShareCard(),
  },
  twitter: {
    card: "summary_large_image",
    title: "Political Markets — Bain Luck",
    description: POLITICS_DESCRIPTION,
    images: defaultShareCard().map((c) => c.url),
  },
};

export default function PoliticsLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return <>{children}</>;
}
