import { fetchFirstScreenExamples } from "@/lib/guess/examples";
import { hasKnownForDeck } from "@/lib/guess/knownForRodeoDeck";

import StartPageClient from "./StartPageClient";

// Server-render with 10-minute revalidation so live examples appear at first
// paint with zero layout shift (#15061, 695: A).
export const revalidate = 600;

export default async function StartPage() {
  const examples = await fetchFirstScreenExamples();
  return <StartPageClient examples={examples} knownForAvailable={hasKnownForDeck()} />;
}
