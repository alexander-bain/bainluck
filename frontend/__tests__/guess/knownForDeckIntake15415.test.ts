import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

import { isValidKnownForChunkFile, type KnownForDeckChunk, type KnownForDeckIndex } from "@/lib/guess/knownForRodeo";
import { loadInitialKnownForDeck } from "@/lib/guess/knownForRodeoDeck";

const FRONTEND_ROOT = path.resolve(__dirname, "..", "..");
const INTAKE_SCRIPT = path.join(FRONTEND_ROOT, "scripts", "known-for-deck-intake.mjs");
const SERVED_DECK_DIR = path.join(FRONTEND_ROOT, "public", "data", "known-for-rodeo");

function exactKeys(obj: object): string[] {
  return Object.keys(obj).sort();
}

function isBareImagePath(value: unknown): value is string {
  return typeof value === "string" && value.startsWith("/") && !value.startsWith("//") && !value.includes("://");
}

describe("#15415 Known For Rodeo deck intake script & served deck shape", () => {
  test("intake script converts a made-up hand-back folder into served index and flat chunk files", () => {
    const tmpRoot = fs.mkdtempSync(path.join(os.tmpdir(), "known-for-intake-"));
    const srcDir = path.join(tmpRoot, "handback");
    const outDir = path.join(tmpRoot, "served");
    try {
      fs.mkdirSync(path.join(srcDir, "deck"), { recursive: true });
      fs.writeFileSync(
        path.join(srcDir, "index.json"),
        JSON.stringify({
          captured: "2026-12-09",
          count: 1,
          files: ["deck/people-0001-madeup.json"],
        }),
        "utf8",
      );
      fs.writeFileSync(
        path.join(srcDir, "deck", "people-0001-madeup.json"),
        JSON.stringify({
          captured: "2026-12-09",
          people: [
            {
              id: 901,
              name: "Mara Quill",
              portrait: "/maraQuillPortrait.jpg",
              top: "c1",
              sourceKnownFor: [1, 2, 3],
              choices: [
                { id: "c1", title: "Harbor Song", year: "2021", art: "/harborSong.jpg", medium: "movie" },
                { id: "c2", title: "Winter Lanterns", year: "2019", art: "/winterLanterns.jpg", medium: "movie" },
                { id: "c3", title: "North Dock", year: "2023", art: "/northDock.jpg", medium: "tv" },
                { id: "c4", title: "Copper Bridge", year: "2017", art: "/copperBridge.jpg", medium: "movie" },
              ],
            },
          ],
        }),
        "utf8",
      );

      execFileSync(process.execPath, [INTAKE_SCRIPT, srcDir, outDir], { encoding: "utf8" });

      const files = fs.readdirSync(outDir).sort();
      expect(files).toEqual(["index.json", "people-0001-madeup.json"]);

      const idx = JSON.parse(fs.readFileSync(path.join(outDir, "index.json"), "utf8")) as KnownForDeckIndex;
      expect(idx).toEqual({
        version: 1,
        captured: "2026-12-09",
        totalPeople: 1,
        chunkSize: 100,
        chunks: [{ file: "people-0001-madeup.json", count: 1 }],
      });

      const chunk = JSON.parse(
        fs.readFileSync(path.join(outDir, "people-0001-madeup.json"), "utf8"),
      ) as KnownForDeckChunk;
      expect(chunk).toEqual({
        captured: "2026-12-09",
        people: [
          {
            id: 901,
            name: "Mara Quill",
            portrait: "/maraQuillPortrait.jpg",
            top: "c1",
            choices: [
              { id: "c1", title: "Harbor Song", year: "2021", poster: "/harborSong.jpg" },
              { id: "c2", title: "Winter Lanterns", year: "2019", poster: "/winterLanterns.jpg" },
              { id: "c3", title: "North Dock", year: "2023", poster: "/northDock.jpg" },
              { id: "c4", title: "Copper Bridge", year: "2017", poster: "/copperBridge.jpg" },
            ],
          },
        ],
      });

      const loaded = loadInitialKnownForDeck(outDir);
      expect(loaded).not.toBeNull();
      expect(loaded!.index.totalPeople).toBe(1);
      expect(loaded!.initialDeck.people).toHaveLength(1);
    } finally {
      fs.rmSync(tmpRoot, { recursive: true, force: true });
    }
  });

  test("real served deck under frontend/public/data/known-for-rodeo holds valid index, files, uniqueness, paths, and < 1 MB size", () => {
    expect(fs.existsSync(SERVED_DECK_DIR)).toBe(true);
    const entries = fs.readdirSync(SERVED_DECK_DIR, { withFileTypes: true });
    expect(entries.every((e) => e.isFile())).toBe(true);

    const actualNames = entries.map((e) => e.name).sort();
    expect(actualNames).toContain("index.json");

    const index = JSON.parse(fs.readFileSync(path.join(SERVED_DECK_DIR, "index.json"), "utf8")) as KnownForDeckIndex;
    expect(exactKeys(index)).toEqual(["captured", "chunkSize", "chunks", "totalPeople", "version"]);
    expect(index.version).toBe(1);
    expect(index.chunkSize).toBe(100);
    expect(index.captured).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    expect(index.chunks.length).toBeGreaterThan(0);

    const expectedNames = ["index.json", ...index.chunks.map((c) => c.file)].sort();
    expect(actualNames).toEqual(expectedNames);

    const totalBytes = entries.reduce(
      (sum, entry) => sum + fs.statSync(path.join(SERVED_DECK_DIR, entry.name)).size,
      0,
    );
    expect(totalBytes).toBeLessThan(1_000_000);

    const seenPersonIds = new Set<number>();
    let chunkCountSum = 0;

    for (const ref of index.chunks) {
      expect(isValidKnownForChunkFile(ref.file)).toBe(true);
      const chunk = JSON.parse(
        fs.readFileSync(path.join(SERVED_DECK_DIR, ref.file), "utf8"),
      ) as KnownForDeckChunk;

      expect(exactKeys(chunk)).toEqual(["captured", "people"]);
      expect(chunk.people).toHaveLength(ref.count);
      chunkCountSum += chunk.people.length;

      for (const person of chunk.people) {
        expect(exactKeys(person)).toEqual(["choices", "id", "name", "portrait", "top"]);
        expect(Number.isInteger(person.id) && person.id > 0).toBe(true);
        expect(seenPersonIds.has(person.id)).toBe(false);
        seenPersonIds.add(person.id);

        expect(typeof person.name).toBe("string");
        expect(person.name.length).toBeGreaterThan(0);
        expect(isBareImagePath(person.portrait)).toBe(true);

        expect(person.choices).toHaveLength(4);
        const choiceIds = person.choices.map((c) => c.id);
        expect(new Set(choiceIds).size).toBe(4);
        expect(choiceIds).toContain(person.top);

        for (const choice of person.choices) {
          expect(exactKeys(choice)).toEqual(["id", "poster", "title", "year"]);
          expect(typeof choice.id).toBe("string");
          expect(choice.id.length).toBeGreaterThan(0);
          expect(typeof choice.title).toBe("string");
          expect(choice.title.length).toBeGreaterThan(0);
          expect(typeof choice.year).toBe("string");
          expect(isBareImagePath(choice.poster)).toBe(true);
        }
      }
    }

    expect(chunkCountSum).toBe(index.totalPeople);

    const loaded = loadInitialKnownForDeck(SERVED_DECK_DIR);
    expect(loaded).not.toBeNull();
    expect(loaded!.index.totalPeople).toBe(index.totalPeople);
    expect(loaded!.index.chunks).toHaveLength(index.chunks.length);
    expect(loaded!.initialDeck.people).toHaveLength(index.chunks[0].count);
  });
});
