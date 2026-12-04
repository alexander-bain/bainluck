/**
 * #14643 — Share metadata & OG image date/time formatting must name its timeZone.
 *
 * Production runs in UTC, so formatting `commence_time` without an explicit
 * `timeZone: "America/Los_Angeles"` turns every evening game (>= 4:00 PM PT)
 * into tomorrow's date in link-preview descriptions (`og:description`,
 * `twitter:description`, `description`).
 */

import fs from "node:fs";
import path from "node:path";
import ts from "typescript";

import { buildEventShareCopy, type EventShareMetaInput } from "@/lib/eventShareMeta";

function findMetadataAndShareFiles(frontendRoot: string): string[] {
  const roots = [path.join(frontendRoot, "app"), path.join(frontendRoot, "lib")];
  const out: string[] = [];
  const namePattern =
    /(opengraph-image|twitter-image|shareMeta|ShareMeta|routeMetadata|\/share\.tsx?$|\/shareCard\.tsx?$)/;
  const exportMetaPattern =
    /\bexport\s+(?:async\s+)?function\s+generateMetadata\b|\bexport\s+const\s+metadata\b/;

  function walk(dir: string) {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      if (entry.name.startsWith(".") || entry.name === "node_modules") continue;
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        walk(full);
      } else if (/\.(ts|tsx)$/.test(entry.name)) {
        const rel = path.relative(frontendRoot, full).replace(/\\/g, "/");
        if (namePattern.test(rel)) {
          out.push(full);
          continue;
        }
        if (rel.startsWith("app/")) {
          const text = fs.readFileSync(full, "utf8");
          if (exportMetaPattern.test(text)) {
            out.push(full);
          }
        }
      }
    }
  }

  for (const r of roots) {
    if (fs.existsSync(r)) walk(r);
  }
  return out.sort();
}

const DATE_TIME_OPTION_KEYS = new Set([
  "weekday",
  "era",
  "year",
  "month",
  "day",
  "dayPeriod",
  "hour",
  "minute",
  "second",
  "fractionalSecondDigits",
  "timeZoneName",
  "dateStyle",
  "timeStyle",
]);

function optionsHasProperty(
  arg: ts.Expression | undefined,
  propName: string,
): { obj: ts.ObjectLiteralExpression | null; hasProp: boolean } {
  if (!arg || !ts.isObjectLiteralExpression(arg)) {
    return { obj: null, hasProp: false };
  }
  const hasProp = arg.properties.some(
    (p) =>
      ts.isPropertyAssignment(p) &&
      ((ts.isIdentifier(p.name) && p.name.text === propName) ||
        (ts.isStringLiteral(p.name) && p.name.text === propName)),
  );
  return { obj: arg, hasProp };
}

function findUnzonedDateFormattingCalls(
  sourceText: string,
  fileLabel: string,
): Array<{ file: string; line: number; call: string }> {
  const sf = ts.createSourceFile(
    fileLabel,
    sourceText,
    ts.ScriptTarget.Latest,
    true,
    fileLabel.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  );
  const violations: Array<{ file: string; line: number; call: string }> = [];

  function checkCall(
    node: ts.CallExpression | ts.NewExpression,
    calleeName: string,
    optsArgIndex: number,
  ) {
    const args = node.arguments ?? [];
    const { obj, hasProp } = optionsHasProperty(args[optsArgIndex], "timeZone");
    if (calleeName === "toLocaleString") {
      // Only enforce on `toLocaleString` when date/time formatting options are supplied.
      const hasDateKey =
        obj !== null &&
        obj.properties.some(
          (p) =>
            ts.isPropertyAssignment(p) &&
            ((ts.isIdentifier(p.name) && DATE_TIME_OPTION_KEYS.has(p.name.text)) ||
              (ts.isStringLiteral(p.name) && DATE_TIME_OPTION_KEYS.has(p.name.text))),
        );
      if (!hasDateKey) return;
    }
    if (!hasProp) {
      const { line } = sf.getLineAndCharacterOfPosition(node.getStart(sf));
      violations.push({ file: fileLabel, line: line + 1, call: calleeName });
    }
  }

  function visit(node: ts.Node) {
    if (ts.isCallExpression(node)) {
      if (ts.isPropertyAccessExpression(node.expression)) {
        const method = node.expression.name.text;
        if (method === "toLocaleDateString" || method === "toLocaleTimeString" || method === "toLocaleString") {
          checkCall(node, method, 1);
        } else if (
          method === "DateTimeFormat" &&
          ts.isIdentifier(node.expression.expression) &&
          node.expression.expression.text === "Intl"
        ) {
          checkCall(node, "Intl.DateTimeFormat", 1);
        }
      }
    } else if (ts.isNewExpression(node)) {
      if (
        ts.isPropertyAccessExpression(node.expression) &&
        ts.isIdentifier(node.expression.expression) &&
        node.expression.expression.text === "Intl" &&
        node.expression.name.text === "DateTimeFormat"
      ) {
        checkCall(node, "new Intl.DateTimeFormat", 1);
      }
    }
    ts.forEachChild(node, visit);
  }

  visit(sf);
  return violations;
}

describe("eventShareMeta formats scheduled day in Pacific time (#14643)", () => {
  afterEach(() => {
    jest.useRealTimers();
  });

  const baseSixersHawks: EventShareMetaInput = {
    away_team: "Philadelphia 76ers",
    home_team: "Atlanta Hawks",
    status: "scheduled",
    current_odds: {
      away_probability: 0.52,
      home_probability: 0.48,
      away_rendered_percent: 52,
      home_rendered_percent: 48,
    },
  };

  it("prints Fri, Dec 4 (never Sat, Dec 5) for a 4:00 PM PT / 7:00 PM ET game under a UTC clock", () => {
    const fourPmPt = "2026-12-05T00:00:00+00:00";
    // Pre-UTC-midnight check (Fri Dec 4 11:30 AM PT / 19:30Z) and pre-tip UTC afternoon
    for (const utcClock of ["2026-12-04T14:48:00Z", "2026-12-04T23:55:00Z"]) {
      jest.useFakeTimers().setSystemTime(new Date(utcClock));
      const copy = buildEventShareCopy(
        { ...baseSixersHawks, commence_time: fourPmPt },
        null,
        Date.parse(utcClock),
      );
      expect(copy.description).toMatch(/^Fri, Dec 4\./);
      expect(copy.description).not.toContain("Sat, Dec 5");
    }
  });

  it("prints the Pacific day for an 11:30 PM PT game on both sides of UTC midnight", () => {
    const elevenThirtyPmPt = "2026-12-05T07:30:00+00:00";
    // Both before UTC midnight (Fri Dec 4 23:30Z) and after UTC midnight (Sat Dec 5 01:00Z & 06:00Z)
    for (const utcClock of [
      "2026-12-04T23:30:00Z",
      "2026-12-05T01:00:00Z",
      "2026-12-05T06:00:00Z",
    ]) {
      jest.useFakeTimers().setSystemTime(new Date(utcClock));
      const copy = buildEventShareCopy(
        { ...baseSixersHawks, commence_time: elevenThirtyPmPt },
        null,
        Date.parse(utcClock),
      );
      expect(copy.description).toMatch(/^Fri, Dec 4\./);
      expect(copy.description).not.toContain("Sat, Dec 5");
    }
  });

  it("also prints the Pacific day across midnight UTC during daylight saving time (PDT)", () => {
    const fivePmPdt = "2026-07-05T00:00:00+00:00";
    const utcClock = Date.parse("2026-07-04T23:00:00Z");
    const copy = buildEventShareCopy(
      { ...baseSixersHawks, commence_time: fivePmPdt },
      null,
      utcClock,
    );
    expect(copy.description).toMatch(/^Sat, Jul 4\./);
  });
});

describe("structural guard: metadata and share-image files must name timeZone (#14643)", () => {
  it("finds zero un-zoned date/time formatting calls across all metadata and share-image files", () => {
    const frontendRoot = path.resolve(__dirname, "..", "..");
    const files = findMetadataAndShareFiles(frontendRoot);
    expect(files.length).toBeGreaterThanOrEqual(20);
    expect(files.some((f) => f.endsWith("lib/eventShareMeta.ts"))).toBe(true);

    const violations = files.flatMap((file) =>
      findUnzonedDateFormattingCalls(
        fs.readFileSync(file, "utf8"),
        path.relative(frontendRoot, file).replace(/\\/g, "/"),
      ),
    );
    expect(violations).toEqual([]);
  });

  it("catches an un-zoned toLocaleDateString or Intl.DateTimeFormat call (negative self-check)", () => {
    const badCode = `
      export function badMeta(d: Date) {
        return d.toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" });
      }
      export function badIntl(d: Date) {
        return new Intl.DateTimeFormat("en-US", { hour: "numeric" }).format(d);
      }
    `;
    expect(findUnzonedDateFormattingCalls(badCode, "lib/sampleShareMeta.ts")).toEqual([
      { file: "lib/sampleShareMeta.ts", line: 3, call: "toLocaleDateString" },
      { file: "lib/sampleShareMeta.ts", line: 6, call: "new Intl.DateTimeFormat" },
    ]);

    const goodCode = `
      export function goodMeta(d: Date) {
        return d.toLocaleDateString("en-US", {
          weekday: "short",
          month: "short",
          day: "numeric",
          timeZone: "America/Los_Angeles",
        });
      }
    `;
    expect(findUnzonedDateFormattingCalls(goodCode, "lib/sampleShareMeta.ts")).toEqual([]);
  });
});
