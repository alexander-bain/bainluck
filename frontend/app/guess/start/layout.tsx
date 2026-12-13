import type { Metadata } from "next";

import { guessShare } from "@/lib/guess/shareMeta";

const TITLE = "Oddly Fun";
const DESCRIPTION = "Guess what the world thinks will happen. Nothing to bet, nothing to buy.";

export const metadata: Metadata = {
  title: TITLE,
  description: DESCRIPTION,
  // Unlisted: a prototype reached only by a link someone sends (#14919).
  robots: { index: false, follow: false },
  // Its own address, title and card when the link is sent: without this a
  // share of this page reads as a share of /guess.
  ...guessShare("/guess/start", TITLE, DESCRIPTION),
};

export default function StartLayout({ children }: { children: React.ReactNode }) {
  return <>{children}</>;
}
