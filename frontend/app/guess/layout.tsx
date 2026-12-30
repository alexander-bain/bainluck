import type { Metadata } from "next";

import { API_URL } from "@/lib/api";
import { APP_STORE_CAMPAIGNS, smartAppBannerContent } from "@/lib/brandCopy";
import { earlyTodayPackScript } from "@/lib/guess/earlyTodayPack";
import { getSiteUrl } from "@/lib/siteUrl";

import GuessRetryScope from "./GuessRetryScope";

const DESCRIPTION = "Fifteen cards in three steps. Guess what the world thinks will happen, then send it to your group.";
const SHARE_TITLE = "Oddly Fun · Bain Luck";
const SHARE_IMAGE = "/guess/opengraph-image";

export const metadata: Metadata = {
  title: "Oddly Fun",
  description: DESCRIPTION,
  alternates: { canonical: "/guess" },
  // #16275: Safari's banner opens the app on the game, not wherever it was last.
  other: { "apple-itunes-app": smartAppBannerContent(APP_STORE_CAMPAIGNS.banner, `${getSiteUrl()}/guess`) },
  // Unlisted: reached only by a link someone sends. Kept out of search indexes
  // while it is being tried with a few groups.
  robots: { index: false, follow: false },
  openGraph: {
    title: SHARE_TITLE,
    description: DESCRIPTION,
    url: "/guess",
    images: [
      {
        url: SHARE_IMAGE,
        width: 1200,
        height: 630,
        alt: "Oddly Fun: 15 cards on Bain Luck. No betting.",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: SHARE_TITLE,
    description: DESCRIPTION,
    images: [SHARE_IMAGE],
  },
};

export default function GuessLayout({ children }: { children: React.ReactNode }) {
  return (
    <>
      {/* A paid ad's link asks for today's cards while the page's code is still loading (#15273). */}
      <script dangerouslySetInnerHTML={{ __html: earlyTodayPackScript(API_URL) }} />
      <GuessRetryScope>{children}</GuessRetryScope>
    </>
  );
}
