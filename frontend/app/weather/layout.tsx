import type { Metadata } from "next";

import { defaultShareCard } from "@/lib/shareCard";

const WEATHER_DESCRIPTION =
  "What's likely next in the weather, each as one clear percentage: temperature, rain, hurricanes and climate.";

export const metadata: Metadata = {
  title: "Weather Predictions",
  description: WEATHER_DESCRIPTION,
  alternates: { canonical: "/weather" },
  openGraph: {
    title: "Weather Predictions — Bain Luck",
    description: WEATHER_DESCRIPTION,
    url: "/weather",
    // LAT-P278: explicit, not inherited. `/discover/stats` proved the
    // root card does not reliably reach a route that declares its own
    // `openGraph` — see `lib/shareCard.ts`.
    images: defaultShareCard(),
  },
  twitter: {
    card: "summary_large_image",
    title: "Weather Predictions — Bain Luck",
    description: WEATHER_DESCRIPTION,
    images: defaultShareCard().map((c) => c.url),
  },
};

export default function WeatherLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return <>{children}</>;
}
