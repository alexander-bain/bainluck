import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

jest.mock("@/hooks", () => ({
  usePageTracking: () => {},
  useScrollDepth: () => {},
  useEngagementTime: () => {},
}));

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ children, href, ...rest }: { children: React.ReactNode; href: unknown }) =>
    React.createElement("a", { href: String(href), ...rest }, children),
}));

jest.mock("@/components/evals/useForwardRecord", () => ({
  useForwardRecord: jest.fn(),
}));

import EvalsPage from "@/app/evals/page";
import { useForwardRecord } from "@/components/evals/useForwardRecord";
import { ALL_COPY_BANS, SUPPLIER_PROSE_BANS, findBannedCopy } from "@/lib/copyBans";
import { PROGRAM_TOP_COPY, STORY_COPY, TERMS } from "@/lib/evals/copy";
import { EVALS_COPY_RULES } from "@/lib/evals/copyRules";
import { calibrationFixture } from "@/lib/evals/fixtures/calibration";
import { forwardRecordView } from "@/lib/evals/forwardRecord";
import { GAP_TARGETS } from "@/lib/evals/gaps";

const useForwardRecordMock = useForwardRecord as jest.Mock;

const BANNED_JARGON =
  /\b(precision|recall|wilson|held[- ]?out|shards?|fixtures?|contracts?|mutations?|fingerprints?|hash(?:es)?|denominators?|confusion|licen[cs]es?|gates?|verdicts?|blend(?:s|ed|ing)?)\b/gi;
const INTERNAL_NAMES =
  /\b(twins?|licen[cs]es?|licensed|exit exams?|golden sets?|sentinels?|AI judge|running red|bite audit|usage[- ]rated)\b/gi;

const BLOCK_TAG_NAMES = new Set([
  "p",
  "div",
  "li",
  "ul",
  "ol",
  "h1",
  "h2",
  "h3",
  "h4",
  "h5",
  "h6",
  "tr",
  "td",
  "th",
  "section",
  "header",
  "figcaption",
  "figure",
]);

/** Extract visible text without regex HTML sanitization (keeps CodeQL clean). */
function extractVisibleText(markup: string, preserveInlineJoins = false): string {
  const chunks: string[] = [];
  let inTag = false;
  let tagBuf = "";
  for (let i = 0; i < markup.length; i += 1) {
    const ch = markup[i];
    if (ch === "<") {
      inTag = true;
      tagBuf = "";
      continue;
    }
    if (inTag) {
      if (ch === ">") {
        inTag = false;
        const name = tagBuf.replace(/^\//, "").split(/[\s/]/)[0].toLowerCase();
        if (!preserveInlineJoins || BLOCK_TAG_NAMES.has(name)) {
          chunks.push(" ");
        }
      } else {
        tagBuf += ch;
      }
      continue;
    }
    chunks.push(ch);
  }
  return chunks
    .join("")
    .replace(/&#x27;/g, "'")
    .replace(/&#x[0-9a-f]+;/gi, " ")
    .replace(/&#\d+;/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function removeNamedTagBlocks(markup: string, names: readonly string[]): string {
  let out = markup;
  for (const name of names) {
    const lower = out.toLowerCase();
    const openNeedle = `<${name}`;
    const closeNeedle = `</${name}>`;
    const parts: string[] = [];
    let cursor = 0;
    while (cursor < out.length) {
      const start = lower.indexOf(openNeedle, cursor);
      if (start < 0) {
        parts.push(out.slice(cursor));
        break;
      }
      const nextCh = lower[start + openNeedle.length] ?? "";
      if (nextCh && nextCh !== " " && nextCh !== ">") {
        parts.push(out.slice(cursor, start + openNeedle.length));
        cursor = start + openNeedle.length;
        continue;
      }
      parts.push(out.slice(cursor, start), " ");
      const close = lower.indexOf(closeNeedle, start + openNeedle.length);
      cursor = close < 0 ? out.length : close + closeNeedle.length;
    }
    out = parts.join("");
  }
  return out;
}

function removeElementsWithAttr(html: string, attr: string): string {
  let out = html;
  const startRe = new RegExp(`<([a-z0-9]+)\\b[^>]*\\b${attr}(?:="")?[^>]*>`, "i");
  while (true) {
    const m = startRe.exec(out);
    if (!m) break;
    const tag = m[1];
    const openRe = new RegExp(`<${tag}\\b[^>]*>`, "gi");
    const closeRe = new RegExp(`</${tag}>`, "gi");
    let depth = 1;
    let cursor = m.index + m[0].length;
    while (depth > 0 && cursor < out.length) {
      openRe.lastIndex = cursor;
      closeRe.lastIndex = cursor;
      const nextOpen = openRe.exec(out);
      const nextClose = closeRe.exec(out);
      if (!nextClose) {
        cursor = out.length;
        break;
      }
      if (nextOpen && nextOpen.index < nextClose.index) {
        depth += 1;
        cursor = nextOpen.index + nextOpen[0].length;
      } else {
        depth -= 1;
        cursor = nextClose.index + nextClose[0].length;
      }
    }
    out = `${out.slice(0, m.index)} ${out.slice(cursor)}`;
  }
  return out;
}

function stripExemptRegions(html: string): string {
  let cleaned = html;
  for (const attr of [
    "data-evals-figure",
    "data-truth-chip",
    "data-evals-ref",
    "data-evals-example",
  ]) {
    cleaned = removeElementsWithAttr(cleaned, attr);
  }
  cleaned = removeNamedTagBlocks(cleaned, ["time", "script", "style", "svg"]);
  return extractVisibleText(cleaned, false);
}

describe("/evals top program list + calibration chapter (#14082, 510: A, 511: A)", () => {
  beforeEach(() => {
    useForwardRecordMock.mockReset();
    useForwardRecordMock.mockReturnValue({
      status: "ready",
      view: forwardRecordView(calibrationFixture()),
      truth: {
        kind: "live",
        asOf: "2026-12-01T06:00:00Z",
        source: { label: "Live calibration", href: "/calibration" },
      },
    });
  });

  it("leads the top list with five measured rows, links calmly to #gaps with zero Screen-1 PLANNED boxes, and keeps all truth/copy rules", () => {
    const html = renderToStaticMarkup(<EvalsPage />);

    const topIdx = html.indexOf('data-evals-program-row="comes-true"');
    const covIdx = html.indexOf('data-evals-program-row="at-least-once"');
    const codeIdx = html.indexOf('data-evals-program-row="code-checks"');
    const speedIdx = html.indexOf('data-evals-program-row="pages-open-fast"');
    const cardQualityIdx = html.indexOf('data-evals-program-row="card-quality"');
    expect(topIdx).toBeGreaterThan(-1);
    expect(covIdx).toBeGreaterThan(topIdx);
    expect(codeIdx).toBeGreaterThan(covIdx);
    expect(speedIdx).toBeGreaterThan(codeIdx);
    expect(cardQualityIdx).toBeGreaterThan(speedIdx);

    const fullText = extractVisibleText(html, true);
    expect(fullText).toContain(PROGRAM_TOP_COPY.heading);
    expect(fullText).toContain(STORY_COPY.comingTrue.title);
    expect(fullText).toContain(PROGRAM_TOP_COPY.gapsLink);
    expect(html).toContain('data-evals-gaps-link=""');
    expect(html).toContain('href="#gaps"');

    // No PLANNED boxes inside Screen 1's program section.
    const programStart = html.indexOf('data-evals-program-top=""');
    const programEnd = html.indexOf("</section>", programStart);
    const programChunk = html.slice(programStart, programEnd);
    expect(programChunk).not.toContain("data-planned-item");
    expect(programChunk).not.toContain(">PLANNED<");

    // Gaps still carry their owning issues and targets.
    for (const key of ["matching-audit", "biggest-first", "discover-mix", "numbers-fresh", "combined-probability"] as const) {
      expect(GAP_TARGETS.gaps[key]).toBeDefined();
    }

    // Every PLANNED item renders the PLANNED chip and zero figures
    for (const m of html.matchAll(/<li[^>]*data-planned-item[^>]*>([\s\S]*?)<\/li>/gi)) {
      expect(m[1]).toContain(">PLANNED<");
      expect(m[1]).not.toContain("data-evals-figure");
    }

    // No bare digits outside exempt elements (Figure / TruthChip / RepoRefLink / Example / time)
    const stripped = stripExemptRegions(html);
    expect(stripped.match(/\d+/g) ?? []).toEqual([]);

    // No copy bans or internal names / glossary jargon above the details fold
    const beforeDetails = html.split("<details")[0];
    const visibleTop = extractVisibleText(beforeDetails, false);
    expect(visibleTop.match(BANNED_JARGON) ?? []).toEqual([]);
    const escapedTerms = TERMS.map((t) =>
      t.term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").toLowerCase()
    );
    const termHits = escapedTerms.filter((t) => new RegExp(`\\b${t}\\b`, "i").test(visibleTop));
    expect(termHits).toEqual([]);

    const noGlossary = removeElementsWithAttr(html, "data-evals-glossary");
    const allVisible = extractVisibleText(noGlossary, false);
    expect(allVisible.match(INTERNAL_NAMES) ?? []).toEqual([]);
    expect(
      findBannedCopy(allVisible, [...ALL_COPY_BANS, ...SUPPLIER_PROSE_BANS, ...EVALS_COPY_RULES])
    ).toEqual([]);
  });

  it("hides live calibration numbers while loading or unavailable", () => {
    useForwardRecordMock.mockReturnValue({ status: "unavailable" });
    const html = renderToStaticMarkup(<EvalsPage />);
    const start = html.indexOf('data-evals-program-row="comes-true"');
    const end = html.indexOf("</li>", start);
    const calChunk = html.slice(start, end);
    expect(calChunk).toContain("Unavailable right now");
    expect(calChunk).not.toContain("data-evals-figure");
  });
});
