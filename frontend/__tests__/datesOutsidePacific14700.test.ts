/**
 * #14700 (Checker list 35) — Dates and times outside Pacific:
 *   Row 1: blend checkpoint clock on the website ends "PT", matching iPhone.
 *   Row 2: declared calendar days (bare YYYY-MM-DD or exact UTC midnight) format
 *          through the one shared calendar-day rule so NY (America/New_York) and
 *          LA (America/Los_Angeles) always read the same day on market cards,
 *          market detail metadata/details sheet, and Search rows.
 */

import { execFileSync } from "child_process";
import fs from "fs";
import path from "path";
import ts from "typescript";

const FRONTEND_ROOT = path.resolve(__dirname, "..");

function transpileAndRunInZone(tz: "America/New_York" | "America/Los_Angeles") {
  const compilerOptions: ts.CompilerOptions = {
    module: ts.ModuleKind.CommonJS,
    target: ts.ScriptTarget.ES2020,
    esModuleInterop: true,
    jsx: ts.JsxEmit.ReactJSX,
  };
  const compile = (rel: string) =>
    ts.transpileModule(
      fs.readFileSync(path.join(FRONTEND_ROOT, rel), "utf8"),
      { compilerOptions },
    ).outputText;

  const modules = {
    "lib/publicationJourney.ts": compile("lib/publicationJourney.ts"),
    "lib/readerClock.ts": compile("lib/readerClock.ts"),
    "lib/gameTimeLabel.ts": compile("lib/gameTimeLabel.ts"),
    "components/atlas/atlasStateCopy.ts": compile("components/atlas/atlasStateCopy.ts"),
    "components/searchFamilyDisplay.ts": compile("components/searchFamilyDisplay.ts"),
  };

  const runner = `
    const Module = require("module");
    const sources = ${JSON.stringify(modules)};
    const cache = {};
    const loadMod = (key) => {
      if (cache[key]) return cache[key].exports;
      const m = new Module(key);
      cache[key] = m;
      const origLoad = m.require.bind(m);
      m.require = (req) => {
        if (req === "@/lib/gameTimeLabel") return loadMod("lib/gameTimeLabel.ts");
        if (req === "@/lib/readerClock") return loadMod("lib/readerClock.ts");
        if (req === "@/lib/marketMapUtils") return {};
        if (req === "@/lib/probabilityDisplay") return { formatProbabilityPercent: (p) => Math.round(p * 100) + "%" };
        if (req === "@/lib/searchSuggestionDisplay") return { stripSeasonYear: (s) => s };
        if (req === "@/lib/discover/leaderOrder") return { answerRung: (xs) => xs[0], inThresholdOrder: () => false };
        return origLoad(req);
      };
      m._compile(sources[key], key);
      return m.exports;
    };

    // Pin wall-clock "now" to Nov 25, 2026 so Dec 6, 2026 is inside Search's 30-day window.
    const fixedNow = Date.UTC(2026, 10, 25, 12, 0, 0);
    Date.now = () => fixedNow;

    const { checkpointClockLabel } = loadMod("lib/publicationJourney.ts");
    const { formatResolvesLabel, formatDeclaredOrInstantDate } = loadMod("lib/gameTimeLabel.ts");
    const { formatAtlasScheduledResolutionPT } = loadMod("components/atlas/atlasStateCopy.ts");
    const { resolutionLabel, answerDateLabel } = loadMod("components/searchFamilyDisplay.ts");

    const inputs = [
      "2026-12-06",
      "2026-12-06T00:00:00Z",
      "2026-12-06T00:00:00+00:00",
    ];
    const results = inputs.map((val) => ({
      input: val,
      card: formatResolvesLabel(val, fixedNow),
      detail: formatAtlasScheduledResolutionPT(val),
      search: resolutionLabel(val),
      answer: answerDateLabel({ resolution_date: val }),
      declared: formatDeclaredOrInstantDate(val, { month: "short", day: "numeric", year: "numeric" }, "en-US"),
    }));
    // 2026-10-05T05:30:00Z is 10:30 PM PDT (and 1:30 AM EDT in NY).
    const checkpoint = checkpointClockLabel({ tMs: Date.UTC(2026, 9, 5, 5, 30, 0) });
    const instantDetail = formatAtlasScheduledResolutionPT("2026-12-06T18:30:00Z");
    process.stdout.write(JSON.stringify({ results, checkpoint, instantDetail }));
  `;

  const stdout = execFileSync(process.execPath, ["-e", runner], {
    env: { ...process.env, TZ: tz },
    encoding: "utf8",
  });
  return JSON.parse(stdout) as {
    results: Array<{
      input: string;
      card: string;
      detail: string;
      search: string;
      answer: string;
      declared: string;
    }>;
    checkpoint: string;
    instantDetail: string;
  };
}

describe("#14700 — Dates and times outside Pacific", () => {
  test("Row 1: checkpoint clock always ends in PT regardless of reader timezone", () => {
    const ny = transpileAndRunInZone("America/New_York");
    const la = transpileAndRunInZone("America/Los_Angeles");

    expect(ny.checkpoint).toBe("10:30 PM PT");
    expect(la.checkpoint).toBe("10:30 PM PT");
  });

  test("Row 2: declared Dec 6 (bare date and midnight UTC) reads the exact same day in New York and Los Angeles", () => {
    const ny = transpileAndRunInZone("America/New_York");
    const la = transpileAndRunInZone("America/Los_Angeles");

    expect(ny).toEqual(la);
    for (const row of ny.results) {
      expect(row.card).toBe("Resolves Dec 6, 2026");
      expect(row.detail).toBe("Dec 6, 2026");
      expect(row.declared).toBe("Dec 6, 2026");
      expect(row.search).toBe("Dec 6");
      expect(row.answer).toBe("Dec 6");
      expect(row.detail).not.toContain("Dec 5");
      expect(row.detail).not.toContain("4:00 PM PT");
    }
    // Real non-midnight resolution instants keep their Pacific clock.
    expect(ny.instantDetail).toBe("Dec 6, 2026, 10:30 AM PT");
  });

  test("Row 3: the older golf tournament page prints midnight-UTC days unchanged in New York and Los Angeles", () => {
    const src = fs.readFileSync(
      path.join(FRONTEND_ROOT, "app/sport/[sport]/[league]/[slug]/page.tsx"),
      "utf8",
    );
    // Run the page's own two date expressions under each reader timezone.
    const expressions = src.match(/new Date\(t\.(?:start|end)_date\)\.toLocaleDateString\([^)]*\)/g) ?? [];
    expect(expressions).toHaveLength(2);

    for (const tz of ["America/New_York", "America/Los_Angeles"]) {
      const stdout = execFileSync(
        process.execPath,
        [
          "-e",
          `const t = { start_date: "2026-12-03T00:00:00+00:00", end_date: "2026-12-06T00:00:00+00:00" };
           process.stdout.write(JSON.stringify([${expressions.join(",")}]));`,
        ],
        { env: { ...process.env, TZ: tz }, encoding: "utf8" },
      );
      expect(JSON.parse(stdout)).toEqual(["Dec 3", "Dec 6, 2026"]);
    }
  });

  test("Class guard: declared-day formatters go through the shared helper rather than raw local date formatting", () => {
    const searchSrc = fs.readFileSync(
      path.join(FRONTEND_ROOT, "components/searchFamilyDisplay.ts"),
      "utf8",
    );
    expect(searchSrc).toContain("formatDeclaredOrInstantDate");
    expect(searchSrc).not.toContain("new Date(date).toLocaleDateString");

    const futuresDetailSrc = fs.readFileSync(
      path.join(FRONTEND_ROOT, "app/futures/[id]/page.tsx"),
      "utf8",
    );
    expect(futuresDetailSrc).toMatch(/formatAtlasScheduledResolutionPT\(\s*market\.resolution_date/);
    expect(futuresDetailSrc).not.toMatch(/formatAtlasTimestampPT\(\s*market\.resolution_date/);

    const sheetSrc = fs.readFileSync(
      path.join(FRONTEND_ROOT, "components/atlas/AtlasDetailsSheet.tsx"),
      "utf8",
    );
    expect(sheetSrc).toContain("formatAtlasScheduledResolutionPT(resolutionDate");
    expect(sheetSrc).not.toContain("formatAtlasTimestampPT(resolutionDate");

    const pubSrc = fs.readFileSync(
      path.join(FRONTEND_ROOT, "lib/publicationJourney.ts"),
      "utf8",
    );
    expect(pubSrc).toMatch(/return `.*\$\{checkpointClockFormat\.format\(new Date\(vertex\.tMs\)\)\} PT`/);
  });
});
