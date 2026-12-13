import type { Metadata } from "next";

import { defaultShareCard } from "@/lib/shareCard";

const ECONOMICS_DESCRIPTION =
  "What's likely next for the economy, each as one clear percentage: Fed rates, inflation, GDP, recession, jobs and the stock indexes.";

export const metadata: Metadata = {
  title: "Economic Forecasts",
  description: ECONOMICS_DESCRIPTION,
  alternates: { canonical: "/economics" },
  openGraph: {
    title: "Economic Forecasts — Bain Luck",
    description: ECONOMICS_DESCRIPTION,
    url: "/economics",
    // LAT-P278: explicit, not inherited. `/discover/stats` proved the
    // root card does not reliably reach a route that declares its own
    // `openGraph` — see `lib/shareCard.ts`.
    images: defaultShareCard(),
  },
  twitter: {
    card: "summary_large_image",
    title: "Economic Forecasts — Bain Luck",
    description: ECONOMICS_DESCRIPTION,
    images: defaultShareCard().map((c) => c.url),
  },
};

export default function EconomicsLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return <>{children}</>;
}
