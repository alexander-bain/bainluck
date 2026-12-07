import GuessPageClient from "./GuessPageClient";

// Keep the reader's entry page prerendered. The score preview has its own route.
export const dynamic = "error";

export default function GuessPage() {
  return <GuessPageClient />;
}
