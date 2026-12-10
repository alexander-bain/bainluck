#!/usr/bin/env node

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const VALID_CHUNK_FILE = /^[a-z0-9._-]+\.json$/i;
const DEFAULT_CHUNK_SIZE = 100;

function fail(message) {
  throw new Error(message);
}

function isBareImagePath(value) {
  return typeof value === "string" && value.startsWith("/") && !value.startsWith("//") && !value.includes("://");
}

function resolveInside(rootDir, relPath) {
  const rootResolved = path.resolve(rootDir);
  const fullPath = path.resolve(rootResolved, relPath);
  if (fullPath !== rootResolved && !fullPath.startsWith(rootResolved + path.sep)) {
    fail(`Hand-back file path escapes source directory: ${relPath}`);
  }
  return fullPath;
}

export function intakeKnownForDeck(sourceDir, outDir) {
  const indexPath = path.join(sourceDir, "index.json");
  const rawIndex = JSON.parse(fs.readFileSync(indexPath, "utf8"));
  if (!rawIndex || typeof rawIndex.captured !== "string" || !Array.isArray(rawIndex.files) || rawIndex.files.length === 0) {
    fail("Invalid hand-back index.json: expected captured string and non-empty files array.");
  }

  const seenPersonIds = new Set();
  const seenFileNames = new Set();
  const chunksMeta = [];
  const chunkFiles = [];
  let totalPeople = 0;
  let totalChoices = 0;

  for (const relFile of rawIndex.files) {
    if (typeof relFile !== "string" || !relFile.trim()) {
      fail("Invalid entry in hand-back files list.");
    }
    const baseName = path.basename(relFile);
    if (!VALID_CHUNK_FILE.test(baseName) || baseName.includes("..") || baseName === "index.json") {
      fail(`Invalid served chunk file name: ${baseName}`);
    }
    if (seenFileNames.has(baseName)) {
      fail(`Duplicate chunk file base name: ${baseName}`);
    }
    seenFileNames.add(baseName);

    const chunkPath = resolveInside(sourceDir, relFile);
    const rawChunk = JSON.parse(fs.readFileSync(chunkPath, "utf8"));
    if (!rawChunk || !Array.isArray(rawChunk.people) || rawChunk.people.length === 0) {
      fail(`Invalid hand-back chunk (${baseName}): expected non-empty people array.`);
    }

    const people = rawChunk.people.map((person) => {
      if (!person || !Number.isInteger(person.id) || person.id <= 0) {
        fail(`Invalid person id in ${baseName}.`);
      }
      if (seenPersonIds.has(person.id)) {
        fail(`Duplicate person id ${person.id} in ${baseName}.`);
      }
      seenPersonIds.add(person.id);

      if (typeof person.name !== "string" || !person.name) {
        fail(`Missing person name for id ${person.id}.`);
      }
      if (!isBareImagePath(person.portrait)) {
        fail(`Invalid portrait path for id ${person.id}.`);
      }
      if (!Array.isArray(person.choices) || person.choices.length !== 4) {
        fail(`Expected 4 choices for id ${person.id}.`);
      }

      const choices = person.choices.map((choice) => {
        if (!choice || typeof choice.id !== "string" || !choice.id) {
          fail(`Invalid choice id for person id ${person.id}.`);
        }
        if (typeof choice.title !== "string" || !choice.title) {
          fail(`Missing choice title for person id ${person.id}, choice ${choice.id}.`);
        }
        if (typeof choice.year !== "string") {
          fail(`Invalid choice year for person id ${person.id}, choice ${choice.id}.`);
        }
        if (!isBareImagePath(choice.art)) {
          fail(`Invalid choice art path for person id ${person.id}, choice ${choice.id}.`);
        }
        return {
          id: choice.id,
          title: choice.title,
          year: choice.year,
          poster: choice.art,
        };
      });

      if (typeof person.top !== "string" || !choices.some((choice) => choice.id === person.top)) {
        fail(`Person id ${person.id} top does not match any of its 4 choices.`);
      }

      totalChoices += choices.length;
      return {
        id: person.id,
        name: person.name,
        portrait: person.portrait,
        top: person.top,
        choices,
      };
    });

    totalPeople += people.length;
    chunksMeta.push({ file: baseName, count: people.length });
    chunkFiles.push({
      file: baseName,
      payload: {
        captured: typeof rawChunk.captured === "string" ? rawChunk.captured : rawIndex.captured,
        people,
      },
    });
  }

  if (typeof rawIndex.count === "number" && rawIndex.count !== totalPeople) {
    fail(`Hand-back count mismatch: index says ${rawIndex.count}, files hold ${totalPeople}.`);
  }

  const servedIndex = {
    version: 1,
    captured: rawIndex.captured,
    totalPeople,
    chunkSize: DEFAULT_CHUNK_SIZE,
    chunks: chunksMeta,
  };

  fs.rmSync(outDir, { recursive: true, force: true });
  fs.mkdirSync(outDir, { recursive: true });

  const indexBytes = Buffer.byteLength(JSON.stringify(servedIndex, null, 2) + "\n", "utf8");
  fs.writeFileSync(path.join(outDir, "index.json"), JSON.stringify(servedIndex, null, 2) + "\n", "utf8");

  let totalBytes = indexBytes;
  for (const entry of chunkFiles) {
    const serialized = JSON.stringify(entry.payload);
    totalBytes += Buffer.byteLength(serialized, "utf8");
    fs.writeFileSync(path.join(outDir, entry.file), serialized, "utf8");
  }

  return {
    captured: rawIndex.captured,
    filesWritten: chunkFiles.length + 1,
    chunkCounts: chunksMeta.map((chunk) => chunk.count),
    totalPeople,
    totalChoices,
    totalBytes,
  };
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === path.resolve(fileURLToPath(import.meta.url));
if (isMain) {
  const sourceArg = process.argv[2];
  if (!sourceArg) {
    console.error("Usage: node frontend/scripts/known-for-deck-intake.mjs <handback-dir> [output-dir]");
    process.exit(1);
  }
  const scriptDir = path.dirname(fileURLToPath(import.meta.url));
  const defaultOutDir = path.resolve(scriptDir, "..", "public", "data", "known-for-rodeo");
  const outArg = process.argv[3] ? path.resolve(process.argv[3]) : defaultOutDir;

  const summary = intakeKnownForDeck(path.resolve(sourceArg), outArg);
  console.log(
    JSON.stringify({
      captured: summary.captured,
      filesWritten: summary.filesWritten,
      totalPeople: summary.totalPeople,
      totalChoices: summary.totalChoices,
      chunkCounts: summary.chunkCounts,
      totalBytes: summary.totalBytes,
    }),
  );
}
