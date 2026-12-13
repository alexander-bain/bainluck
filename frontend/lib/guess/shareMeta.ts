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

import type { Metadata } from "next";

import { assertRoutePath } from "@/lib/routeMetadata";

/** The game's own card, drawn by `app/guess/opengraph-image.tsx`. */
export const GUESS_SHARE_IMAGE = "/guess/opengraph-image";

export function guessShare(path: string, title: string, description: string): Metadata {
  assertRoutePath(path);
  const shareTitle = `${title} · Bain Luck`;
  return {
    alternates: { canonical: path },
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
