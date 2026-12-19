import {
  isValidKnownForChunkFile,
  KNOWN_FOR_DECK_PUBLIC_BASE,
  type KnownForDeckChunk,
} from "./knownForRodeo";

export async function fetchKnownForDeckChunk(file: string): Promise<KnownForDeckChunk> {
  if (!isValidKnownForChunkFile(file)) {
    throw new Error("Invalid deck chunk filename.");
  }
  const response = await fetch(`${KNOWN_FOR_DECK_PUBLIC_BASE}/${encodeURIComponent(file)}`);
  if (!response.ok) {
    throw new Error("Could not load deck chunk.");
  }
  const parsed = (await response.json()) as Partial<KnownForDeckChunk>;
  if (!parsed || !Array.isArray(parsed.people)) {
    throw new Error("Invalid deck chunk shape.");
  }
  return {
    captured: typeof parsed.captured === "string" ? parsed.captured : undefined,
    people: parsed.people,
  };
}
