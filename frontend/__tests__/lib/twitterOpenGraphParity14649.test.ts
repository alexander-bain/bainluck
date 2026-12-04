import * as fs from "fs";
import * as path from "path";
import type { Metadata } from "next";

const FRONTEND_DIR = path.resolve(__dirname, "../..");
const APP_DIR = path.join(FRONTEND_DIR, "app");
const BUILT_HTML_DIR = path.join(FRONTEND_DIR, ".next/server/app");

function walk(dir: string, keep: (name: string) => boolean): string[] {
  if (!fs.existsSync(dir)) return [];
  const out: string[] = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) out.push(...walk(full, keep));
    else if (keep(entry.name)) out.push(full);
  }
  return out;
}

function stripComments(source: string): string {
  return source
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/^\s*\/\/.*$/gm, "");
}

function hasOpenGraphWithoutTwitter(source: string): boolean {
  const cleaned = stripComments(source);
  const declaresOpenGraph = /\bopenGraph\s*:/.test(cleaned);
  const declaresTwitter = /\btwitter\s*:/.test(cleaned);
  return declaresOpenGraph && !declaresTwitter;
}

function meta(html: string, key: string): string | null {
  const patterns = [
    new RegExp(`<meta[^>]+(?:property|name)="${key}"[^>]*content="([^"]*)"`, "i"),
    new RegExp(`<meta[^>]+content="([^"]*)"[^>]*(?:property|name)="${key}"`, "i"),
  ];
  for (const re of patterns) {
    const m = html.match(re);
    if (m) return m[1];
  }
  return null;
}

function imageTargetKey(raw: string): string {
  const parsed = new URL(raw);
  // Next.js appends a cache-busting content-hash query (`?82a41744c7f8e34e`) to
  // segment `opengraph-image.tsx` file conventions while explicit `twitter.images`
  // keeps the clean route path; strip purely opaque hash-only query strings.
  const isBareHashQuery = /^\?[0-9a-f]{8,}$/i.test(parsed.search);
  return `${parsed.origin}${parsed.pathname}${isBareHashQuery ? "" : parsed.search}`;
}

const UPDATED_LAYOUT_ROUTES = [
  "guess",
  "calibration",
  "discover",
  "economics",
  "entertainment",
  "evals",
  "play",
  "politics",
  "sports",
  "weather",
] as const;

describe("openGraph / twitter metadata parity (#14649)", () => {
  it("every app route declaring openGraph also declares twitter", () => {
    const routeFiles = walk(APP_DIR, (name) => name === "page.tsx" || name === "layout.tsx");
    expect(routeFiles.length).toBeGreaterThanOrEqual(40);

    const missingTwitter = routeFiles
      .filter((file) => hasOpenGraphWithoutTwitter(fs.readFileSync(file, "utf8")))
      .map((file) => path.relative(APP_DIR, file));

    expect(missingTwitter).toEqual([]);
  });

  it("negative control: catches a route declaring openGraph without twitter", () => {
    const badSnippet = `
      export const metadata = {
        title: "Demo",
        openGraph: { title: "Demo", description: "Desc" },
      };
    `;
    const goodSnippet = `
      export const metadata = {
        title: "Demo",
        openGraph: { title: "Demo", description: "Desc" },
        twitter: { card: "summary_large_image", title: "Demo", description: "Desc" },
      };
    `;
    expect(hasOpenGraphWithoutTwitter(badSnippet)).toBe(true);
    expect(hasOpenGraphWithoutTwitter(goodSnippet)).toBe(false);
  });

  it("matches twitter and openGraph fields across all updated static layouts", async () => {
    for (const route of UPDATED_LAYOUT_ROUTES) {
      const mod = (await import(`@/app/${route}/layout`)) as { metadata?: Metadata };
      const og = mod.metadata?.openGraph;
      const tw = mod.metadata?.twitter;
      expect(og).toBeDefined();
      expect(tw).toBeDefined();
      expect(tw?.title).toBe(og?.title);
      expect(tw?.description).toBe(og?.description);
    }

    const guessMod = (await import("@/app/guess/layout")) as { metadata?: Metadata };
    const guessOg = guessMod.metadata?.openGraph;
    const guessTw = guessMod.metadata?.twitter;
    expect(guessOg?.images).toEqual([
      expect.objectContaining({
        url: "/guess/opengraph-image",
        width: 1200,
        height: 630,
      }),
    ]);
    expect(guessTw?.images).toEqual(["/guess/opengraph-image"]);
  });

  it("/guess opengraph-image uses clear clover mark and Call 140 copy", () => {
    const source = fs.readFileSync(
      path.join(APP_DIR, "guess", "opengraph-image.tsx"),
      "utf8"
    );
    expect(source).toContain("BRAND_CLEAR_MARK_DATA_URI");
    expect(source).not.toContain("BRAND_DRAWING_DATA_URI");
    expect(source).toContain("Guess what the world thinks will happen.");
    expect(source).toContain("See how close you get. No betting.");
    expect(source).toContain("15 cards");
    expect(source).toContain("Guess the");
    expect(source).toContain("Chance");
    expect(source).toContain("CARD 1 / 15");
    expect(source).toContain("What&apos;s the chance?");
    expect(source).toContain("bainluck.com/guess");
  });

  const hasBuiltHtml = fs.existsSync(BUILT_HTML_DIR);
  (hasBuiltHtml ? it : it.skip)(
    "built HTML pages render matching og and twitter meta tags (including /guess)",
    () => {
      const htmlFiles = walk(BUILT_HTML_DIR, (name) => name.endsWith(".html"));
      expect(htmlFiles.length).toBeGreaterThanOrEqual(20);

      const mismatches: string[] = [];
      for (const file of htmlFiles) {
        const rel = path.relative(BUILT_HTML_DIR, file);
        if (rel === "grade.html" || rel.startsWith("grade" + path.sep)) {
          continue;
        }
        const html = fs.readFileSync(file, "utf8");
        const ogTitle = meta(html, "og:title");
        const twTitle = meta(html, "twitter:title");
        const ogDesc = meta(html, "og:description");
        const twDesc = meta(html, "twitter:description");
        const ogImage = meta(html, "og:image");
        const twImage = meta(html, "twitter:image");

        if (ogTitle && twTitle !== ogTitle) {
          mismatches.push(`${rel}: twitter:title=${twTitle} !== og:title=${ogTitle}`);
        }
        if (ogDesc && twDesc !== ogDesc) {
          mismatches.push(`${rel}: twitter:description=${twDesc} !== og:description=${ogDesc}`);
        }
        if (ogImage && (!twImage || imageTargetKey(twImage) !== imageTargetKey(ogImage))) {
          mismatches.push(`${rel}: twitter:image=${twImage} !== og:image=${ogImage}`);
        }
      }
      expect(mismatches).toEqual([]);

      const guessHtml = fs.readFileSync(path.join(BUILT_HTML_DIR, "guess.html"), "utf8");
      const guessOgImage = meta(guessHtml, "og:image");
      const guessTwImage = meta(guessHtml, "twitter:image");
      expect(guessOgImage).toMatch(
        /^https:\/\/www\.bainluck\.com\/guess\/opengraph-image(?:\?[0-9a-f]+)?$/
      );
      expect(guessTwImage).toBe("https://www.bainluck.com/guess/opengraph-image");
      expect(meta(guessHtml, "twitter:title")).toBe(meta(guessHtml, "og:title"));
      expect(meta(guessHtml, "twitter:description")).toBe(
        meta(guessHtml, "og:description")
      );
    }
  );
});
