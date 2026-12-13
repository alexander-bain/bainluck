// /guess — THE PAGE KEEPS ITS PROMISES (425: C, 426: A, 429: A).
//
//   1. It is unlisted: kept out of search indexes, with its own canonical
//      address and an explicit share card.
//   2. It is frontend-only: nothing under `app/guess` or `lib/guess` calls the
//      network. No table, no API, no account.
//   3. It is not one of the held-back prediction surfaces (#6445, #12601): it
//      mounts none of their components and links to none of their routes.
//   4. It carries the three GA4 hooks above its first return.
//   5. It follows the design system: tokens and palette classes, light only,
//      never a hex colour.
//   6. What it prints on first paint passes the site's copy bans.

import fs from "fs";
import path from "path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import ChanceGame from "@/app/guess/ChanceGame";
import GuessLoading from "@/app/guess/loading";
import { alt as guessShareAlt } from "@/app/guess/opengraph-image";
import * as guessPage from "@/app/guess/page";
import { ALL_COPY_BANS, findBannedCopy, visibleTextFromHtml } from "@/lib/copyBans";
import { GUESS_PACK } from "@/lib/guess/pack";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

const ROOT = path.join(__dirname, "..", "..");
const read = (rel: string) => fs.readFileSync(path.join(ROOT, rel), "utf8");
const filesIn = (rel: string) =>
  fs
    .readdirSync(path.join(ROOT, rel))
    .filter((f) => /\.tsx?$/.test(f))
    .map((f) => `${rel}/${f}`);

function stripComments(source: string): string {
  return source
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .split("\n")
    .map((line) => line.replace(/(^|\s)\/\/.*$/, ""))
    .join("\n");
}

const PAGE_FILES = filesIn("app/guess");
const LIB_FILES = filesIn("lib/guess");

describe("/guess — the page", () => {
  it("provides a first-paint loading status for navigation within the game routes", () => {
    const html = renderToStaticMarkup(<GuessLoading />);
    expect(html).toContain('role="status"');
    expect(visibleTextFromHtml(html)).toContain("Loading the game");
  });

  it("revalidates /guess every 10 minutes for server examples and renders without a pack read", async () => {
    const fetchSpy = jest.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({ examples: [] }),
    } as unknown as Response);
    try {
      expect(guessPage.dynamic).toBe("error");
      expect(guessPage.revalidate).toBe(600);
      expect(guessPage).not.toHaveProperty("generateMetadata");
      const element = await guessPage.default();
      expect(visibleTextFromHtml(renderToStaticMarkup(element))).toContain("Loading today");
      expect(fetchSpy).toHaveBeenCalledTimes(1);
      expect(String(fetchSpy.mock.calls[0]?.[0])).toContain("/api/guess/examples");
      expect(
        (fetchSpy.mock.calls[0]?.[1] as { next?: { revalidate?: number } } | undefined)?.next?.revalidate,
      ).toBe(600);
    } finally {
      fetchSpy.mockRestore();
    }
  });

  it("is unlisted, with its own canonical address and an explicit share card", async () => {
    const { metadata } = await import("@/app/guess/layout");
    expect(metadata.robots).toEqual({ index: false, follow: false });
    expect(metadata.alternates).toEqual({ canonical: "/guess" });
    expect(metadata.openGraph?.url).toBe("/guess");
    expect(metadata.openGraph?.images).toEqual([
      {
        url: "/guess/opengraph-image",
        width: 1200,
        height: 630,
        alt: guessShareAlt,
      },
    ]);
    expect(metadata.twitter?.images).toEqual(["/guess/opengraph-image"]);
    expect(metadata.title).toBe("Oddly Fun");
  });

  it("calls the three GA4 hooks above its first return", () => {
    const code = stripComments(read("app/guess/GuessPageClient.tsx"));
    const firstReturn = code.indexOf("return");
    for (const hook of ["usePageTracking(", "useScrollDepth(", "useEngagementTime("]) {
      const at = code.indexOf(hook);
      expect(at).toBeGreaterThan(0);
      expect(at).toBeLessThan(firstReturn);
    }
    // Its own page kind, present in all three lists the hooks are typed by.
    expect(code.match(/pageType: "guess"/g)?.length).toBe(3);
    expect(read("lib/analytics/types.ts").match(/\| 'guess'/g)?.length).toBe(3);
  });

  it("sits inside the site's own page frame: no second <main>, no full-height box that pushes the footer away", () => {
    for (const file of PAGE_FILES) {
      const code = stripComments(read(file));
      expect({ file, main: /<main\b/.test(code) }).toEqual({ file, main: false });
      expect({ file, tall: /min-h-screen/.test(code) }).toEqual({ file, tall: false });
    }
  });

  it("reaches only /api/guess endpoints (plus anonymous bug reports) and touches no accounts, websockets, or external URLs", () => {
    for (const file of [...PAGE_FILES, ...LIB_FILES]) {
      const code = stripComments(read(file));
      expect({ file, badProto: /XMLHttpRequest|sendBeacon|WebSocket/.test(code) }).toEqual({ file, badProto: false });
      const apiMatches = Array.from(code.matchAll(/\/api\/[a-zA-Z0-9_/-]*/g), (m) => m[0]);
      for (const route of apiMatches) {
        // #15010 (Decision 666: A): board-name reports reuse the existing anonymous bug-report route.
        expect(route.startsWith("/api/guess/") || route === "/api/feedback/bug-report").toBe(true);
      }
      expect({ file, externalUrl: /https?:\/\/(?!localhost)/.test(code) }).toEqual({ file, externalUrl: false });
    }
  });

  it("is not a held-back prediction surface: none of their components, routes or switches", () => {
    const banned = ["DailyChallengeCard", "GuessCard", "ResolutionCard", "ResolutionGroup", "ChallengeModal"];
    const routes = ["/daily", "/challenge", "/discover/stats", "/discover/scorecard", "/play"];
    for (const file of [...PAGE_FILES, ...LIB_FILES]) {
      const code = stripComments(read(file));
      for (const name of banned) expect({ file, name, hit: code.includes(name) }).toEqual({ file, name, hit: false });
      for (const route of routes) {
        for (const q of ['"', "'", "`"]) expect(code.includes(`${q}${route}${q}`)).toBe(false);
      }
    }
  });

  it("follows the design system: light only, no hex colours, no inline colour", () => {
    // Satori OG share pictures render outside the DOM/CSS custom-property tree
    // and cannot read `var(--...)` tokens (matching app/opengraph-image.tsx and
    // app/futures/[id]/opengraph-image.tsx). Only that file is exempt by name.
    const OG_IMAGE_FILE = "app/guess/opengraph-image.tsx";
    const hasDisallowedHex = (file: string, code: string) =>
      file !== OG_IMAGE_FILE && /#[0-9a-fA-F]{3,8}\b/.test(code);

    for (const file of PAGE_FILES) {
      const code = stripComments(read(file));
      expect({ file, dark: /\bdark:/.test(code) }).toEqual({ file, dark: false });
      expect({ file, hex: hasDisallowedHex(file, code) }).toEqual({ file, hex: false });
      expect({ file, rgb: /\brgba?\(|\bhsla?\(/.test(code) }).toEqual({ file, rgb: false });
    }
    // Negative control: the hex exemption belongs strictly to opengraph-image.tsx by name.
    expect(hasDisallowedHex("app/guess/page.tsx", 'const c = "#111827";')).toBe(true);
    expect(hasDisallowedHex(OG_IMAGE_FILE, 'const c = "#111827";')).toBe(false);
  });

  it("opens on a screen that asks for a name, says when the numbers were read, and passes the copy bans", async () => {
    const fetchSpy = jest.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({ examples: [] }),
    } as unknown as Response);
    try {
      const Page = (await import("@/app/guess/page")).default;
      const shellHtml = renderToStaticMarkup(await Page());
      const shellText = visibleTextFromHtml(shellHtml);
      expect(shellText).toContain("Oddly Fun");
      expect(findBannedCopy(shellText, ALL_COPY_BANS).map((h) => h.ban.id)).toEqual([]);
      expect(shellText).not.toMatch(/\bquestions?\b/i);
    } finally {
      fetchSpy.mockRestore();
    }

    const html = renderToStaticMarkup(<ChanceGame pack={GUESS_PACK} />);
    const text = visibleTextFromHtml(html);
    expect(text).toContain("Oddly Fun");
    expect(text).toContain("Your name on the board (optional)");
    expect(text).toContain(
      "Guess what the world thinks will happen. Beat Pure Luck, then beat the people you know.",
    );
    expect(text).not.toContain("Just for fun");
    expect(text).toContain(`Numbers as of ${GUESS_PACK.asOf}`);
    expect(html).toContain('data-testid="start-button"');
    expect(findBannedCopy(text, ALL_COPY_BANS).map((h) => h.ban.id)).toEqual([]);
    expect(text).not.toMatch(/\bquestions?\b/i);
  });

  it("prints no banned word in any sentence written into the game's own files", () => {
    // The screens after the first are reached by playing, so their sentences
    // are read from source: every quoted string and every run of JSX text.
    for (const file of PAGE_FILES) {
      const code = stripComments(read(file));
      const pieces = [
        ...Array.from(code.matchAll(/>([^<>{}]{12,})</g), (m) => m[1]),
        ...Array.from(code.matchAll(/[`"]([A-Z][^`"\n]{14,})[`"]/g), (m) => m[1]),
      ].map((s) => s.replace(/\$\{[^}]*\}/g, "X").replace(/&apos;/g, "'").replace(/&quot;/g, '"').trim());
      for (const piece of pieces) {
        if (/^[a-z-]+(\s[a-z0-9:[\]\/.%-]+)+$/.test(piece)) continue; // a class list, not a sentence
        expect({ file, piece, hits: findBannedCopy(piece, ALL_COPY_BANS).map((h) => h.ban.id) }).toEqual({ file, piece, hits: [] });
        expect({ file, piece, word: /\b(questions?|stale|blend|priced?|curated|cohort|bids?)\b/i.test(piece) }).toEqual({ file, piece, word: false });
      }
    }
  });
});
