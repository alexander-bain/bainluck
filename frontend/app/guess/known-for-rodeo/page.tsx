import type { Metadata } from "next";
import { loadInitialKnownForDeck } from "@/lib/guess/knownForRodeoDeck";
import { guessShare } from "@/lib/guess/shareMeta";
import KnownForRodeo from "./KnownForRodeo";

export const metadata: Metadata = {
  title: "Known For Rodeo",
  description: "Pick the film or TV series a person is best known for.",
  robots: { index: false, follow: false },
  ...guessShare("/guess/known-for-rodeo", "Known For Rodeo", "Pick the film or TV series a person is best known for."),
};

export default function KnownForRodeoPage() {
  const initial = loadInitialKnownForDeck();
  return (
    <KnownForRodeo
      initialIndex={initial?.index ?? null}
      initialChunkFile={initial?.initialChunkFile ?? null}
      initialDeck={initial?.initialDeck ?? null}
    />
  );
}
