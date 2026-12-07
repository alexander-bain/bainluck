import type { Metadata } from "next";

import { guessShare } from "@/lib/guess/shareMeta";

const TITLE = "Oddly Fun Rodeo";
const DESCRIPTION = "Sliders, one after another. Stay within 20 points of what the world thinks and keep the run going.";

export const metadata: Metadata = {
  title: TITLE,
  description: DESCRIPTION,
  // Unlisted: a prototype reached only by a link someone sends (#14919).
  robots: { index: false, follow: false },
  // Its own address, title and card when the link is sent: without this a
  // share of this page reads as a share of /guess.
  ...guessShare("/guess/rodeo", TITLE, DESCRIPTION),
};

export default function RodeoLayout({ children }: { children: React.ReactNode }) {
  return <>{children}</>;
}
