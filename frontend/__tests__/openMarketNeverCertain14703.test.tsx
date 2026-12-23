/**
 * #14703: nothing still open prints a flat "0%" or "100%".
 *
 * A quote sitting exactly on 0 or 1 has hit its floor or its ceiling. The answer
 * has not arrived, so an open market prints "<1%" and ">99%". Once it has
 * settled the same two numbers are the result and print plainly, beside the
 * result's own words.
 *
 * The first half pins the shared formatters at the four values the ruling names.
 * The second half is the guard for the class: a page that writes its own percent
 * is a page that never hears the rule, which is how the category pages kept
 * printing "0%" after the shared formatter was fixed twice.
 */
import { readdirSync, readFileSync, statSync } from "fs";
import { join, relative } from "path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { formatProbability } from "@/lib/api";
import { probabilityCellText } from "@/lib/probabilityCellText";
import {
  formatGroupedProbability,
  formatOpenPercent,
  formatProbabilityPercent,
  openPercentParts,
} from "@/lib/probabilityDisplay";
import { formatPlacementCell } from "@/components/PlacementGrid";
import QuantityGroup from "@/components/QuantityGroup";

const visible = (html: string) =>
  html.replace(/<[^>]+>/g, " ").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/\s+/g, " ").trim();

describe("#14703: the shared formatters, open and settled", () => {
  test.each([
    [0, "<1%", "0%"],
    [0.004, "<1%", "<1%"],
    [0.996, ">99%", ">99%"],
    [1, ">99%", "100%"],
  ])("%p prints %s while open and %s once settled", (p, open, settled) => {
    expect(formatProbabilityPercent(p, { open: true })).toBe(open);
    expect(formatProbabilityPercent(p, { open: false })).toBe(settled);
    expect(formatProbability(p, { open: true })).toBe(open);
    expect(formatProbability(p)).toBe(settled);
    // The percent-scaled twin the category pages use, open only.
    expect(formatOpenPercent(p * 100)).toBe(open);
  });

  test("a whole number the server already chose keeps the rule at both ends", () => {
    expect(formatProbabilityPercent(0, { rendered: 0, open: true })).toBe("<1%");
    expect(formatProbabilityPercent(1, { rendered: 100, open: true })).toBe(">99%");
    expect(openPercentParts(100, 100)).toEqual({ marker: ">", digits: "99" });
  });

  test("ordinary numbers and missing ones do not move", () => {
    for (const p of [0.01, 0.195, 0.5, 0.62, 0.99]) {
      expect(formatProbabilityPercent(p, { open: true })).toBe(formatProbabilityPercent(p));
    }
    expect(formatProbabilityPercent(null, { open: true })).toBe(formatProbabilityPercent(null));
  });

  test("the grid's one-decimal cells bound both ends while open", () => {
    expect([probabilityCellText(0, true), probabilityCellText(1, true)]).toEqual(["<0.1%", ">99.9%"]);
    expect([probabilityCellText(0), probabilityCellText(1)]).toEqual(["0%", "100%"]);
  });

  test("a collection's row is open unless the server marks it out", () => {
    expect(formatGroupedProbability({ probability: 0, rendered_percent: 0 })).toBe("<1%");
    expect(formatGroupedProbability({ probability: 0, rendered_percent: 0, settled_out: true })).toBe("0%");
    // An older payload that carries only the whole number hears the rule too.
    expect(formatGroupedProbability({ rendered_percent: 100 })).toBe(">99%");
  });

  test("a finish still being played for is never certain", () => {
    expect([formatPlacementCell(0), formatPlacementCell(1), formatPlacementCell(0.4)]).toEqual(["<1%", ">99%", "40%"]);
  });
});

describe("#14703: a ladder, open and over", () => {
  const rungs = [
    { key: 1, label: "Above 3", probability: 1 },
    { key: 2, label: "Above 4", probability: 0.4 },
    { key: 3, label: "Above 5", probability: 0 },
  ];

  test("open: a rung already reached is >99%, one at the floor is <1%", () => {
    const text = visible(renderToStaticMarkup(<QuantityGroup rungs={rungs} />));
    expect(text).toMatch(/>99%/);
    expect(text).toMatch(/<1%/);
    expect(text).not.toMatch(/100%|(^| )0%/);
  });

  test("over: the numbers are plain, and a graded rung says its result", () => {
    const text = visible(
      renderToStaticMarkup(
        <QuantityGroup settled rungs={[{ ...rungs[0], verdict: "won" as const }, rungs[1], { ...rungs[2], verdict: "lost" as const }]} />,
      ),
    );
    expect(text).toMatch(/Won/);
    expect(text).toMatch(/Lost/);
    expect(text).not.toMatch(/>99%|<1%/);
  });
});

describe("#14703: nobody writes a percent by hand on the category pages", () => {
  const ROOT = process.cwd();
  const DIRS = [
    "app/economics",
    "app/entertainment",
    "app/politics",
    "app/weather",
    "components/economics",
    "components/entertainment",
    "components/politics",
    "components/weather",
  ];
  const files = (dir: string): string[] => {
    let names: string[];
    try {
      names = readdirSync(join(ROOT, dir));
    } catch {
      return [];
    }
    return names.flatMap((name) => {
      const path = join(ROOT, dir, name);
      if (statSync(path).isDirectory()) return files(join(dir, name));
      return /\.tsx?$/.test(name) ? [path] : [];
    });
  };

  /**
   * A chance rounded on the spot and followed by a `%` the reader sees: JSX text
   * `{Math.round(x)}%`, or a template that is not a CSS length.
   */
  const HAND_MADE = /(?:\{|\$\{)\s*(?:Math\.round\([^{}]*\)|[^{}]*\.toFixed\(\d\))\s*\}\s*%/;
  /** Lengths, not claims: bar widths and offsets. */
  const GEOMETRY = /\b(?:width|height|left|right|top|bottom|minWidth|maxWidth|flexBasis|transform|background|gridTemplateColumns)\b\s*[:=]/;
  /**
   * What is left, each one a number that is not a chance of something open.
   * A new line here needs the same reason; a line that goes away must go here too.
   */
  const ALLOWED: Record<string, number> = {
    "app/entertainment/page.tsx": 1, // how far a price moved
    "app/politics/page.tsx": 2, // how far a price moved; the president bars' one-decimal number
    "components/economics/atoms.tsx": 1, // the Fed grid cell, bounded at both ends just above
  };

  test("the scan reads real files", () => {
    expect(DIRS.flatMap(files).length).toBeGreaterThan(10);
    expect(HAND_MADE.test("<b>{Math.round(m.prob)}%</b>")).toBe(true);
    expect(HAND_MADE.test("`${(p * 100).toFixed(0)}%`")).toBe(true);
    expect(HAND_MADE.test("{formatOpenPercent(m.prob)}")).toBe(false);
  });

  test("every printed chance goes through the shared formatter", () => {
    const found: Record<string, string[]> = {};
    for (const path of DIRS.flatMap(files)) {
      const name = relative(ROOT, path);
      readFileSync(path, "utf8")
        .split("\n")
        .forEach((line, i) => {
          if (/^\s*(?:\*|\/\/|\{?\/\*)/.test(line)) return;
          if (HAND_MADE.test(line) && !GEOMETRY.test(line)) (found[name] ??= []).push(`${i + 1}: ${line.trim()}`);
        });
    }
    const over = Object.entries(found).filter(([name, lines]) => lines.length > (ALLOWED[name] ?? 0));
    expect(over).toEqual([]);
  });
});
