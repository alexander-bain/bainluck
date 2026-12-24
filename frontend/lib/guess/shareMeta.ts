// What a page under /guess says about itself when its link is sent (#14919).
//
// WHY THIS EXISTS. Next hands a child page its parent's `openGraph` whole when
// the child declares none. A page at /guess/rodeo that declared only its
// canonical therefore told every chat app "I am /guess": the share was a share
// of the daily game. `__tests__/shareUnfurl.test.ts` reads the built pages and
// refuses that, and it is right to.
//
// A child that declares `openGraph` replaces the parent's, picture included, so
// this states all of it: the page's own address, its own title and words, and
// the game's card.
//
// Safari's banner inherits the same way (#16275). A page that names no address
// of its own hands "Open" its parent's, and the Showdown page would open the
// day's game.

import type { Metadata } from "next";

import { APP_STORE_CAMPAIGNS, smartAppBannerContent } from "@/lib/brandCopy";
import { assertRoutePath } from "@/lib/routeMetadata";
import { getSiteUrl } from "@/lib/siteUrl";

/** The game's own card, drawn by `app/guess/opengraph-image.tsx`. */
export const GUESS_SHARE_IMAGE = "/guess/opengraph-image";

/** `appPath` is the address Safari's banner opens in the app, when it is not the page's canonical one. */
export function guessShare(path: string, title: string, description: string, appPath: string = path): Metadata {
  assertRoutePath(path);
  const shareTitle = `${title} · Bain Luck`;
  return {
    alternates: { canonical: path },
    other: { "apple-itunes-app": smartAppBannerContent(APP_STORE_CAMPAIGNS.banner, `${getSiteUrl()}${appPath}`) },
    openGraph: {
      title: shareTitle,
      description,
      url: path,
      images: [
        {
          url: GUESS_SHARE_IMAGE,
          width: 1200,
          height: 630,
          alt: "Oddly Fun on Bain Luck. No betting.",
        },
      ],
    },
    twitter: {
      card: "summary_large_image",
      title: shareTitle,
      description,
      images: [GUESS_SHARE_IMAGE],
    },
  };
}
