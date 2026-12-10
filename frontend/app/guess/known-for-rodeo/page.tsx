import type { Metadata } from "next";
import { guessShare } from "@/lib/guess/shareMeta";
import type { KnownForDeck } from "@/lib/guess/knownForRodeo";
import deck from "./deck.json";
import KnownForRodeo from "./KnownForRodeo";

export const metadata: Metadata = {
  title: "Known For Rodeo",
  description: "Pick the film or TV series a person is best known for.",
  robots: { index: false, follow: false },
  ...guessShare("/guess/known-for-rodeo", "Known For Rodeo", "Pick the film or TV series a person is best known for."),
};

export default function KnownForRodeoPage() {
  return <KnownForRodeo deck={deck satisfies KnownForDeck} />;
}
