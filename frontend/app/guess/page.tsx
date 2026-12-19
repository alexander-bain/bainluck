import { fetchFirstScreenExamples } from "@/lib/guess/examples";

import GuessPageClient from "./GuessPageClient";

// Server-render with 10-minute revalidation so live examples appear at first
// paint on `/guess` with zero layout shift (matching `/guess/start`).
export const dynamic = "error";
export const revalidate = 600;

export default async function GuessPage() {
  const examples = await fetchFirstScreenExamples();
  return <GuessPageClient initialExamples={examples} />;
}
