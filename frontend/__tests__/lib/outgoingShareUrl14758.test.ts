/**
 * #14758 — THE ONE OUTGOING SHARE-LINK BUILDER FOR THE WEBSITE, AND ITS GUARD.
 *
 * Every link the website hands out must come from `buildOutgoingShareUrl` in
 * `frontend/lib/share.ts` with:
 *   - `utm_source=share`
 *   - `utm_medium=web`
 *   - `utm_campaign=<surface>` (`card` | `page` | `game` | `my_stuff` | `menu`)
 *   - `content_type`
 *   - `item_id`
 *
 * Extra surface query params (e.g. `group`, `d`, `s`) and `hash` survive intact,
 * while the five attribution parameters cannot be overridden by callers.
 *
 * The source-scan guards below also ensure:
 *   1. No file outside `lib/share.ts` constructs `utm_source=share` by hand.
 *   2. Zero callers remain on the retired `buildDiscoverShareUrl`.
 *   3. `buildShareUrl` stays restricted to `layout.tsx` metadata / OpenGraph.
 *   4. Every Discover card that shares goes through `buildOutgoingShareUrl` with
 *      `surface: "card"`.
 *   5. Any file outside `PENDING_OUTGOING_SHARE_SITES` that invokes
 *      `navigator.share` / `shareContent` or copies a site URL via
 *      `clipboard.writeText` must route through `buildOutgoingShareUrl`.
 */

import { readFileSync, readdirSync } from "fs";
import { join, relative } from "path";
import { buildOutgoingShareUrl } from "@/lib/share";
import type { OutgoingShareSurface } from "@/lib/types";

import { playFiles } from "../helpers/playSource";

const FRONTEND_ROOT = join(__dirname, "../..");
const SCAN_DIRS = ["app", "components", "lib"].map((d) => join(FRONTEND_ROOT, d));

function sourceFiles(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) return sourceFiles(full);
    return /\.(ts|tsx)$/.test(entry.name) ? [full] : [];
  });
}

function stripComments(source: string): string {
  return source
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/^[ \t]*\/\/.*$/gm, "")
    .replace(/(?<!:)\/\/.*$/gm, "");
}

function allFrontendSources(): { rel: string; code: string }[] {
  return SCAN_DIRS.flatMap((dir) => sourceFiles(dir)).map((full) => ({
    rel: relative(FRONTEND_ROOT, full).replace(/\\/g, "/"),
    code: stripComments(readFileSync(full, "utf8")),
  }));
}

describe("#14758 — buildOutgoingShareUrl", () => {
  const ORIGINAL_SITE_URL = process.env.NEXT_PUBLIC_SITE_URL;

  afterEach(() => {
    if (ORIGINAL_SITE_URL === undefined) {
      delete process.env.NEXT_PUBLIC_SITE_URL;
    } else {
      process.env.NEXT_PUBLIC_SITE_URL = ORIGINAL_SITE_URL;
    }
  });

  const SURFACES: OutgoingShareSurface[] = ["card", "page", "game", "my_stuff", "menu"];

  it.each(SURFACES)("stamps canonical params for surface %s", (surface) => {
    delete process.env.NEXT_PUBLIC_SITE_URL;
    const raw = buildOutgoingShareUrl({
      path: "/events/12345",
      surface,
      contentType: "event",
      itemId: 12345,
    });
    const url = new URL(raw);
    expect(url.origin).toBe("https://www.bainluck.com");
    expect(url.pathname).toBe("/events/12345");
    expect(url.searchParams.get("utm_source")).toBe("share");
    expect(url.searchParams.get("utm_medium")).toBe("web");
    expect(url.searchParams.get("utm_campaign")).toBe(surface);
    expect(url.searchParams.get("content_type")).toBe("event");
    expect(url.searchParams.get("item_id")).toBe("12345");
  });

  it("preserves extra params and hash while normalizing paths and skipping empty params", () => {
    delete process.env.NEXT_PUBLIC_SITE_URL;
    const raw = buildOutgoingShareUrl({
      path: "guess?existing=keep",
      surface: "game",
      contentType: "game",
      itemId: "2025-01-15",
      params: {
        group: "abc123",
        d: "2025-01-15",
        s: "4/5",
        omittedNull: null,
        omittedUndefined: undefined,
        omittedEmpty: "",
      },
      hash: "g-abc123",
    });
    const url = new URL(raw);
    expect(url.pathname).toBe("/guess");
    expect(url.searchParams.get("existing")).toBe("keep");
    expect(url.searchParams.get("group")).toBe("abc123");
    expect(url.searchParams.get("d")).toBe("2025-01-15");
    expect(url.searchParams.get("s")).toBe("4/5");
    expect(url.searchParams.has("omittedNull")).toBe(false);
    expect(url.searchParams.has("omittedUndefined")).toBe(false);
    expect(url.searchParams.has("omittedEmpty")).toBe(false);
    expect(url.searchParams.get("utm_source")).toBe("share");
    expect(url.searchParams.get("utm_medium")).toBe("web");
    expect(url.searchParams.get("utm_campaign")).toBe("game");
    expect(url.searchParams.get("content_type")).toBe("game");
    expect(url.searchParams.get("item_id")).toBe("2025-01-15");
    expect(url.hash).toBe("#g-abc123");
  });

  it("keeps leading # on hash intact and respects NEXT_PUBLIC_SITE_URL", () => {
    process.env.NEXT_PUBLIC_SITE_URL = "https://preview.bainluck.com/";
    const raw = buildOutgoingShareUrl({
      path: "/futures/99",
      surface: "page",
      contentType: "futures",
      itemId: 99,
      hash: "#chart",
    });
    const url = new URL(raw);
    expect(url.origin).toBe("https://preview.bainluck.com");
    expect(url.hash).toBe("#chart");
  });

  it("does not allow path query params or params object to override the five attribution params", () => {
    delete process.env.NEXT_PUBLIC_SITE_URL;
    const raw = buildOutgoingShareUrl({
      path: "/discover?utm_source=evil&utm_medium=discover&utm_campaign=other&content_type=grid&item_id=wrong",
      surface: "my_stuff",
      contentType: "my_odds",
      itemId: "teams-1-2",
      params: {
        utm_source: "override",
        utm_medium: "override",
        utm_campaign: "override",
        content_type: "override",
        item_id: "override",
        teams: "1,2",
      },
    });
    const url = new URL(raw);
    expect(url.searchParams.get("teams")).toBe("1,2");
    expect(url.searchParams.get("utm_source")).toBe("share");
    expect(url.searchParams.get("utm_medium")).toBe("web");
    expect(url.searchParams.get("utm_campaign")).toBe("my_stuff");
    expect(url.searchParams.get("content_type")).toBe("my_odds");
    expect(url.searchParams.get("item_id")).toBe("teams-1-2");
  });
});

describe("#14758 — source-scan guards", () => {
  const sources = allFrontendSources();

  it("forbids hand-built utm_source=share outside lib/share.ts", () => {
    const offenders = sources
      .filter(({ rel }) => rel !== "lib/share.ts")
      .filter(({ code }) => {
        const buildsShareQuery =
          /utm_source\s*=\s*share/.test(code) ||
          /utm_source\s*:\s*["']share["']/.test(code) ||
          /searchParams\.(?:set|append)\(\s*["']utm_source["']/.test(code);
        return buildsShareQuery;
      })
      .map(({ rel }) => rel);

    expect(offenders).toEqual([]);
  });

  it("removes all callers of the retired buildDiscoverShareUrl helper", () => {
    const callers = sources
      .filter(({ code }) => /\bbuildDiscoverShareUrl\b/.test(code))
      .map(({ rel }) => rel);

    expect(callers).toEqual([]);
  });

  it("restricts buildShareUrl to lib/share.ts and layout metadata/OG files", () => {
    const unexpected = sources
      .filter(({ rel }) => rel !== "lib/share.ts" && !rel.endsWith("/layout.tsx"))
      .filter(({ code }) => /\bbuildShareUrl\s*\(/.test(code))
      .map(({ rel }) => rel);

    expect(unexpected).toEqual([]);
  });

  it("wires every Discover card share caller through buildOutgoingShareUrl with surface card", () => {
    const EXPECTED_DISCOVER_SHARE_CARDS = [
      "components/discover/BundleActionBar.tsx",
      "components/discover/ComparisonCard.tsx",
      "components/discover/ConceptCard.tsx",
      "components/discover/EventCard.tsx",
      "components/discover/FuturesCard.tsx",
      "components/discover/GuessCard.tsx",
      "components/discover/TournamentCard.tsx",
    ];

    const discoverCardSources = sources.filter(
      ({ rel }) => rel.startsWith("components/discover/") && rel !== "components/discover/shared.tsx"
    );

    const shareCallingCards = discoverCardSources
      .filter(
        ({ code }) =>
          /\bshareUrl\s*=/.test(code) ||
          /\bnavigator\.share\b/.test(code) ||
          /\bshareContent\s*\(/.test(code)
      )
      .map(({ rel }) => rel)
      .sort();

    expect(shareCallingCards).toEqual([...EXPECTED_DISCOVER_SHARE_CARDS].sort());

    const missingBuilder = discoverCardSources
      .filter(({ rel }) => shareCallingCards.includes(rel))
      .filter(
        ({ code }) =>
          !/\bbuildOutgoingShareUrl\s*\(/.test(code) ||
          !/surface:\s*["']card["']/.test(code)
      )
      .map(({ rel }) => rel);

    expect(missingBuilder).toEqual([]);
  });

  it("requires any new outgoing share/copy-link site to use buildOutgoingShareUrl (pending allowlist pinned exact)", () => {
    // Existing non-Discover share surfaces scheduled for items 2 and 3 of #14758
    // (after #14762 lands on master). Shrink this list as each migrates; never add to it.
    const PENDING_OUTGOING_SHARE_SITES = [
      "app/challenge/[id]/page.tsx",
      "app/daily/page.tsx",
      "app/my-stuff/page.tsx",
    ].sort();

    const outgoingShareSites = sources
      .filter(
        ({ rel }) =>
          (rel.startsWith("app/") || rel.startsWith("components/")) &&
          rel !== "components/discover/shared.tsx"
      )
      .filter(({ code }) => {
        const invokesNativeShare = /\bnavigator\.share\b/.test(code) || /\bshareContent\s*\(/.test(code);
        const copiesSiteUrl =
          /clipboard\.writeText\s*\(/.test(code) &&
          /(?:window\.location\.(?:origin|href)|getSiteUrl\(|https?:\/\/(?:www\.)?bainluck\.com)/.test(code);
        return invokesNativeShare || copiesSiteUrl;
      })
      .map(({ rel }) => rel);

    // The Daily is one screen in many files: one builds its links, others share them. So it is read as one.
    const daily = playFiles("app/guess/DailyGame.tsx");
    const unmigratedWithoutBuilder = outgoingShareSites
      .filter((rel) => {
        const screen = daily.includes(rel) ? daily : [rel];
        return !sources.some((s) => screen.includes(s.rel) && /\bbuildOutgoingShareUrl\s*\(/.test(s.code));
      })
      .sort();

    expect(unmigratedWithoutBuilder).toEqual(PENDING_OUTGOING_SHARE_SITES);
  });
});
