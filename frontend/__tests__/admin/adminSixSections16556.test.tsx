/**
 * The admin area is six sections (#16556, from 22 pages).
 *
 * What these hold: every old address lands on the exact tab that replaced it, no
 * tab exists without a screen or a way to reach it, and Market Fact Check keeps
 * its own address, because a phone can hold unsent answers for that page.
 */
import fs from "fs";
import path from "path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { NextRequest } from "next/server";

let mockPathname = "/admin";
let mockLevel = "owner";

jest.mock("next/navigation", () => ({ usePathname: () => mockPathname }));
jest.mock("@/components/admin/AdminAuthProvider", () => ({
  useAdminAuth: () => ({
    secret: "s",
    mode: "account",
    email: "owner@example.com",
    accessLevel: mockLevel,
    clearSecret: jest.fn(),
  }),
}));

import AdminSidebar from "@/components/admin/AdminSidebar";
import { ADMIN_SCREENS } from "@/app/admin/_views/screens";
import {
  ADMIN_SECTIONS,
  MARKET_FACT_CHECK_HREF,
  OLD_ADMIN_ADDRESSES,
  adminHref,
  adminScreenKey,
  adminSection,
  adminSectionForPath,
  newAdminAddress,
  resolveAdminPlace,
} from "@/lib/adminSections";

const ROOT = path.resolve(__dirname, "../..");
const ADMIN = path.join(ROOT, "app/admin");
const MOVED = path.join(ADMIN, "(moved)");

const read = (rel: string) => fs.readFileSync(path.join(ROOT, rel), "utf8");
/** Comments blanked out, with the line numbers kept: they may name an old address or an issue. */
const withoutComments = (src: string) =>
  src
    .replace(/\/\*[\s\S]*?\*\//g, (comment) => comment.replace(/[^\n]/g, ""))
    .replace(/^[ \t]*\/\/.*$/gm, "");
const folders = (dir: string) =>
  fs.readdirSync(dir, { withFileTypes: true }).filter((e) => e.isDirectory()).map((e) => e.name).sort();

function sources(dir: string): string[] {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) return entry.name === "node_modules" ? [] : sources(full);
    return /\.tsx?$/.test(entry.name) ? [full] : [];
  });
}

/** The screen an address opens, found the way the page finds it. */
function screenAt(address: string): string {
  const url = new URL(address, "https://www.bainluck.com");
  const section = ADMIN_SECTIONS.find((s) => s.href === url.pathname);
  if (!section) throw new Error(`${address} is not one of the six sections`);
  return adminScreenKey(section, resolveAdminPlace(section, url.searchParams));
}

/** Every address the 22 pages had that is no longer a page, and what must open there now. */
const MUST_OPEN: Record<string, string> = {
  "cohort-views": "data/sources/groups",
  "containers-kit-preview": "content/card-preview/containers",
  eval: "data/playoff-fixes",
  "feed-review": "content/review/boost",
  "groupings-preview": "content/card-preview/groupings",
  "guess-quality": "content/daily-game",
  "kit-v1-preview": "content/card-preview/samples",
  "kit-v1-real-sets": "content/card-preview/real-sets",
  "label-pass": "content/proposed",
  labeling: "content/review/cards",
  "labeling-coverage": "content/coverage",
  "source-intelligence": "data/sources/compare",
  story: "health",
  taxonomy: "data/categories",
  "team-clusters": "data/team-duplicates",
};

describe("six sections", () => {
  it("are these six, in this order", () => {
    expect(ADMIN_SECTIONS.map((s) => [s.label, s.href])).toEqual([
      ["Health", "/admin"],
      ["Analytics", "/admin/analytics"],
      ["Content Quality", "/admin/discover-quality"],
      ["Data & Matching", "/admin/matching"],
      ["Bug Reports", "/admin/bug-reports"],
      ["Access & Invites", "/admin/access"],
    ]);
  });

  it("have the tabs Alex approved", () => {
    const tabs = (key: "content" | "data") => (adminSection(key).tabs ?? []).map((t) => t.label);
    expect(tabs("content")).toEqual([
      "Overview",
      "Review",
      "Daily game",
      "Proposed changes",
      "Grading coverage",
      "Card preview",
    ]);
    expect(tabs("data")).toEqual([
      "Matching",
      "Sources",
      "Team duplicates",
      "Playoff fixes & history",
      "Categories",
    ]);
  });

  it("are the only pages left, beside Market Fact Check", () => {
    expect(folders(ADMIN)).toEqual([
      "(moved)",
      "_views",
      "access",
      "analytics",
      "bug-reports",
      "cu-labeling",
      "discover-quality",
      "matching",
    ]);
    const pages = sources(ADMIN).filter((f) => path.basename(f) === "page.tsx");
    expect(pages.map((p) => path.relative(ADMIN, p)).sort()).toEqual([
      "access/page.tsx",
      "analytics/page.tsx",
      "bug-reports/page.tsx",
      "cu-labeling/page.tsx",
      "discover-quality/page.tsx",
      "matching/page.tsx",
      "page.tsx",
    ]);
  });

  it("count every visit: each page calls the three tracking hooks", () => {
    for (const rel of ["page.tsx", "analytics/page.tsx", "discover-quality/page.tsx", "matching/page.tsx", "bug-reports/page.tsx", "access/page.tsx"]) {
      const src = read(`app/admin/${rel}`);
      for (const hook of ["usePageTracking(", "useScrollDepth(", "useEngagementTime("]) {
        expect([rel, hook, src.includes(hook)]).toEqual([rel, hook, true]);
      }
    }
  });

  it("give every tab a screen, and every screen a tab", () => {
    const wanted = ADMIN_SECTIONS.flatMap((section) =>
      (section.tabs ?? []).flatMap((tab) =>
        (tab.views ?? [undefined]).map((view) => screenAt(adminHref(section, tab.key, view?.key))),
      ),
    );
    expect(wanted.sort()).toEqual(Object.keys(ADMIN_SCREENS).sort());
    expect(new Set(wanted).size).toBe(wanted.length);
  });

  it("open the first tab for a name that does not exist, never a blank page", () => {
    expect(screenAt("/admin/discover-quality?tab=nope")).toBe("content/overview");
    expect(screenAt("/admin/discover-quality?tab=review&view=nope")).toBe("content/review/cards");
    // A screen name on its own means nothing without its tab.
    expect(screenAt("/admin/matching?view=groups")).toBe("data/matching");
  });
});

describe("old addresses", () => {
  it("each open the exact screen that replaced them", () => {
    expect(Object.keys(OLD_ADMIN_ADDRESSES).sort()).toEqual(Object.keys(MUST_OPEN).sort());
    for (const [name, screen] of Object.entries(MUST_OPEN)) {
      expect([name, screenAt(newAdminAddress(name) as string)]).toEqual([name, screen]);
    }
  });

  it("each have a forward and nothing else, so none can turn into a 404 or a page", () => {
    expect(folders(MOVED)).toEqual(Object.keys(MUST_OPEN).sort());
    for (const name of folders(MOVED)) {
      expect(fs.readdirSync(path.join(MOVED, name))).toEqual(["route.ts"]);
      expect(read(`app/admin/(moved)/${name}/route.ts`).trim()).toBe('export { GET } from "../forward";');
    }
  });

  it("answer with a temporary redirect that works on any host", async () => {
    for (const name of Object.keys(MUST_OPEN)) {
      const { GET } = await import(`@/app/admin/(moved)/${name}/route`);
      const res: Response = GET(new NextRequest(`https://preview.example/admin/${name}`));
      expect([name, res.status, res.headers.get("location")]).toEqual([name, 307, OLD_ADMIN_ADDRESSES[name]]);
    }
  });

  it("keep the rest of the address, and never carry a secret along", () => {
    const carry = (name: string, search: string) => newAdminAddress(name, new URLSearchParams(search));
    expect(carry("containers-kit-preview", "debug=1")).toBe(
      "/admin/discover-quality?tab=card-preview&view=containers&debug=1",
    );
    expect(carry("story", "story=3")).toBe("/admin");
    expect(carry("eval", "secret=hunter2&_rsc=1abc")).toBe("/admin/matching?tab=playoff-fixes");
    // The old address cannot be talked into another tab.
    expect(carry("eval", "tab=categories&view=groups")).toBe("/admin/matching?tab=playoff-fixes");
  });

  it("are not guessed at: a name that never existed is still not found", () => {
    for (const name of ["nope", "constructor", "toString", "__proto__", ""]) {
      expect(newAdminAddress(name)).toBeNull();
    }
  });

  it("are linked from nowhere in the site", () => {
    const old = new RegExp(`/admin/(?:${Object.keys(MUST_OPEN).join("|")})(?![\\w-])`);
    // Some server paths share an old page's name.
    const code = (src: string) => withoutComments(src).replace(/\/api\/admin\/[\w-]+/g, "");
    const hits = ["app", "components", "lib", "hooks"]
      .flatMap((dir) => sources(path.join(ROOT, dir)))
      .filter((file) => old.test(code(fs.readFileSync(file, "utf8"))))
      .map((file) => path.relative(ROOT, file));
    expect(hits).toEqual([]);
  });
});

describe("Market Fact Check", () => {
  it("keeps its own address and is never forwarded", () => {
    expect(MARKET_FACT_CHECK_HREF).toBe("/admin/cu-labeling");
    expect(newAdminAddress("cu-labeling")).toBeNull();
    expect(folders(MOVED)).not.toContain("cu-labeling");
    expect(fs.existsSync(path.join(ADMIN, "cu-labeling/page.tsx"))).toBe(true);
    expect(read("app/admin/cu-labeling/page.tsx")).not.toMatch(/\bredirect\(|router\.(?:push|replace)\(/);
  });

  it("is linked from Content Quality, and marks that section as the open one", () => {
    expect(adminSection("content").links).toContainEqual({
      label: "Market Fact Check",
      href: MARKET_FACT_CHECK_HREF,
    });
    expect(adminSectionForPath(MARKET_FACT_CHECK_HREF)?.key).toBe("content");
  });
});

describe("the sidebar", () => {
  const links = (level: string, pathname = "/admin") => {
    mockLevel = level;
    mockPathname = pathname;
    const html = renderToStaticMarkup(<AdminSidebar />);
    const nav = html.slice(html.indexOf('aria-label="Admin"'));
    return Array.from(nav.matchAll(/<a[^>]*href="([^"]+)"[^>]*>/g)).map((m) => ({
      href: m[1],
      open: m[0].includes('aria-current="page"'),
    }));
  };

  it("shows the owner six links and nothing else", () => {
    expect(links("owner").map((l) => l.href)).toEqual(ADMIN_SECTIONS.map((s) => s.href));
  });

  it("does not offer Access & Invites to anyone the server would refuse", () => {
    expect(links("admin").map((l) => l.href)).toEqual(
      ADMIN_SECTIONS.map((s) => s.href).filter((href) => href !== "/admin/access"),
    );
  });

  it("marks the section you are in, once", () => {
    for (const section of ADMIN_SECTIONS) {
      expect(links("owner", section.href).filter((l) => l.open).map((l) => l.href)).toEqual([section.href]);
    }
  });

  it("has no walkthrough left in it", () => {
    for (const rel of ["components/admin/AdminSidebar.tsx", "app/admin/layout.tsx"]) {
      expect(read(rel)).not.toMatch(/walkthrough|StoryMode|\/admin\/story/i);
    }
    expect(fs.existsSync(path.join(ROOT, "components/admin/StoryMode.tsx"))).toBe(false);
  });
});

describe("the look", () => {
  // Light mode only, from the tokens in globals.css. These shared cards belong to
  // other work in progress and are not part of this rule yet.
  const NOT_YET = new Set([
    "components/admin/AdminAuthProvider.tsx",
    "components/admin/AdminEvalsStrip.tsx",
    "components/admin/DiagnosisCard.tsx",
    "components/admin/UnifiedLabelCard.tsx",
  ]);
  const PALETTE =
    /\b(?:bg|text|border|ring|from|via|to|fill|stroke|divide|accent|decoration)-(?:white|black|(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)-\d{2,3})\b/;

  it("uses the design tokens only: no dark classes, no hex, no raw colours", () => {
    const files = [
      ...sources(ADMIN).filter((f) => !f.includes(`${path.sep}cu-labeling${path.sep}`)),
      ...fs
        .readdirSync(path.join(ROOT, "components/admin"))
        .filter((f) => f.endsWith(".tsx"))
        .map((f) => path.join(ROOT, "components/admin", f)),
    ];
    expect(files.length).toBeGreaterThan(40);
    const bad = files
      .map((file) => [path.relative(ROOT, file), withoutComments(fs.readFileSync(file, "utf8"))] as const)
      .filter(([rel]) => !NOT_YET.has(rel))
      .flatMap(([rel, src]) =>
        src.split("\n").flatMap((line, i) =>
          /\bdark:/.test(line) || /["'`[]#[0-9a-fA-F]{3,8}["'`\]]/.test(line) || PALETTE.test(line)
            ? [`${rel}:${i + 1} ${line.trim().slice(0, 100)}`]
            : [],
        ),
      );
    expect(bad).toEqual([]);
  });
});
