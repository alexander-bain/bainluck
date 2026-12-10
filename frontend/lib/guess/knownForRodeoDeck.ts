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

function defaultDeckDir(): string {
  const cwd = process.cwd();
  const publicRoot = fs.existsSync(path.join(cwd, "public"))
    ? path.join(cwd, "public")
    : path.join(cwd, "frontend", "public");
  return path.join(publicRoot, "data", "known-for-rodeo");
}

function readJsonFile<T>(filePath: string): T | null {
  try {
    if (!fs.existsSync(filePath) || !fs.statSync(filePath).isFile()) return null;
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

export function hasKnownForDeck(dir = defaultDeckDir()): boolean {
  const index = readDeckIndex(dir);
  if (!index) return false;
  const firstFile = path.join(dir, index.chunks[0].file);
  try {
    return fs.existsSync(firstFile) && fs.statSync(firstFile).isFile();
  } catch {
    return false;
  }
}

export function loadInitialKnownForDeck(dir = defaultDeckDir()): LoadedInitialKnownForDeck | null {
  const index = readDeckIndex(dir);
  if (!index) return null;

  // Load only the index and the first chunk to start; never read the whole deck at once.
  const firstChunkFile = index.chunks[0].file;
  const chunk = readJsonFile<Partial<KnownForDeckChunk>>(path.join(dir, firstChunkFile));
  if (!chunk || !Array.isArray(chunk.people) || chunk.people.length === 0) {
    return null;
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
