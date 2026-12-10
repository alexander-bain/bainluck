import type { Metadata } from "next";

import { guessShare } from "@/lib/guess/shareMeta";

import { SHOWDOWN_WAY } from "../waysCopy";

const TITLE = "Oddly Fun Showdown";
const DESCRIPTION = SHOWDOWN_WAY.line;

export const metadata: Metadata = {
  title: TITLE,
  description: DESCRIPTION,
  // Unlisted: a prototype reached only by a link someone sends (#14919).
  robots: { index: false, follow: false },
  // Its own address, title and card when the link is sent: without this a
  // share of this page reads as a share of /guess.
  ...guessShare("/guess/showdown", TITLE, DESCRIPTION),
};

export default function ShowdownLayout({ children }: { children: React.ReactNode }) {
  return <>{children}</>;
}
