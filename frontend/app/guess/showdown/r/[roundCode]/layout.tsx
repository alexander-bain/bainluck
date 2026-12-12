import type { Metadata } from "next";

import { guessShare } from "@/lib/guess/shareMeta";

import { SHOWDOWN_WAY } from "../../../waysCopy";

const TITLE = "Oddly Fun Showdown";
const DESCRIPTION = SHOWDOWN_WAY.line;

export const metadata: Metadata = {
  title: TITLE,
  description: DESCRIPTION,
  robots: { index: false, follow: false },
  ...guessShare("/guess/showdown", TITLE, DESCRIPTION),
};

export default function ShowdownRoundLinkLayout({ children }: { children: React.ReactNode }) {
  return <>{children}</>;
}
