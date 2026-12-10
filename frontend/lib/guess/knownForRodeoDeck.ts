import fs from "node:fs";
import path from "node:path";

import {
  isValidKnownForChunkFile,
  type KnownForDeck,
  type KnownForDeckChunk,
  type KnownForDeckIndex,
} from "./knownForRodeo";

export interface LoadedInitialKnownForDeck {
  index: KnownForDeckIndex;
  initialChunkFile: string;
  initialDeck: KnownForDeck;
}

function candidateDeckDirs(dir?: string): string[] {
  if (dir) return [dir];
  const cwd = process.cwd();
  return [
    path.join(cwd, "public", "data", "known-for-rodeo"),
    path.join(cwd, "frontend", "public", "data", "known-for-rodeo"),
  ];
}

function readJsonFile<T>(filePath: string): T | null {
  try {
    return JSON.parse(fs.readFileSync(filePath, "utf8")) as T;
  } catch {
    return null;
  }
}

function readDeckIndex(dir: string): KnownForDeckIndex | null {
  const parsed = readJsonFile<Partial<KnownForDeckIndex>>(path.join(dir, "index.json"));
  if (
    !parsed ||
    !Array.isArray(parsed.chunks) ||
    parsed.chunks.length === 0 ||
    typeof parsed.captured !== "string"
  ) {
    return null;
  }
  const chunks = parsed.chunks.filter(
    (entry): entry is KnownForDeckIndex["chunks"][number] =>
      Boolean(entry) &&
      typeof entry.file === "string" &&
      isValidKnownForChunkFile(entry.file) &&
      typeof entry.count === "number" &&
      entry.count > 0,
  );
  if (chunks.length !== parsed.chunks.length) return null;

  const totalPeople =
    typeof parsed.totalPeople === "number" && parsed.totalPeople > 0
      ? parsed.totalPeople
      : chunks.reduce((sum, entry) => sum + entry.count, 0);
  const chunkSize =
    typeof parsed.chunkSize === "number" && parsed.chunkSize > 0
      ? parsed.chunkSize
      : chunks[0].count;

  return {
    version: parsed.version,
    captured: parsed.captured,
    totalPeople,
    chunkSize,
    chunks,
  };
}

export function loadInitialKnownForDeck(dir?: string): LoadedInitialKnownForDeck | null {
  for (const candidate of candidateDeckDirs(dir)) {
    const index = readDeckIndex(candidate);
    if (!index) continue;

    // Load only the index and the first chunk to start; never read the whole deck at once.
    const firstChunkFile = index.chunks[0].file;
    const chunk = readJsonFile<Partial<KnownForDeckChunk>>(path.join(candidate, firstChunkFile));
    if (!chunk || !Array.isArray(chunk.people) || chunk.people.length === 0) {
      continue;
    }

    return {
      index,
      initialChunkFile: firstChunkFile,
      initialDeck: {
        captured: typeof chunk.captured === "string" ? chunk.captured : index.captured,
        people: chunk.people,
      },
    };
  }
  return null;
}

export function hasKnownForDeck(dir?: string): boolean {
  return loadInitialKnownForDeck(dir) !== null;
}
