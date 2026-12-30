import type { Metadata } from "next";

import { guessShare } from "@/lib/guess/shareMeta";
import { isValidShowdownRoundCode } from "@/lib/guess/showdownApi";

import { SHOWDOWN_WAY } from "../../../waysCopy";

const TITLE = "Oddly Fun Showdown";
const DESCRIPTION = SHOWDOWN_WAY.line;

export function generateMetadata({ params }: { params: { roundCode: string } }): Metadata {
  // #16275: Safari's banner names this round, so "Open" can land on it. A code
  // that cannot be a round opens Showdown.
  const appPath = isValidShowdownRoundCode(params.roundCode)
    ? `/guess/showdown/r/${params.roundCode}`
    : undefined;
  return {
    title: TITLE,
    description: DESCRIPTION,
    robots: { index: false, follow: false },
    ...guessShare("/guess/showdown", TITLE, DESCRIPTION, appPath),
  };
}

export default function ShowdownRoundLinkLayout({ children }: { children: React.ReactNode }) {
  return <>{children}</>;
}
