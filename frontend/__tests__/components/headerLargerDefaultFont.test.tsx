/**
 * #11476: with a larger browser default font the header's search box lay on top
 * of the "My Stuff" tab.
 *
 * The header's sizes are in rem and grow with the reader's default font; the `md`
 * breakpoint, where the tabs appear, is 768 CSS px and does not. So between 768px
 * and 48rem of THEIR size the one line has no room, and `globals.css` gives the
 * tabs a line of their own there. These tests read that rule, check that it hits
 * the header as it is drawn, and add up the widths for every size and window.
 */

import React from "react";
import fs from "fs";
import path from "path";
import postcss, { type AtRule, type Rule } from "postcss";
import { renderToStaticMarkup } from "react-dom/server";
import defaultTheme from "tailwindcss/defaultTheme";

jest.mock("next/navigation", () => ({ usePathname: () => "/sports" }));
jest.mock("@/components/Analytics", () => ({ useAnalyticsContext: () => ({ track: () => {} }) }));

import DesktopNav from "@/components/DesktopNav";

const FRONTEND_ROOT = path.join(__dirname, "..", "..");
const read = (file: string) => fs.readFileSync(path.join(FRONTEND_ROOT, file), "utf8");
const MD_PX = parseFloat(defaultTheme.screens.md);
const NAV = 'nav[aria-label="Main navigation"]';

/** The header's own-line rule: its width range and what it sets per selector. */
function ownLineRule() {
  let found: { minPx: number; maxRem: number; sets: Record<string, Record<string, string>> } | null = null;
  postcss.parse(read("app/globals.css")).walkAtRules("media", (at: AtRule) => {
    const range = /^\(min-width: ([\d.]+)px\) and \(max-width: ([\d.]+)rem\)$/.exec(at.params);
    if (!range || !at.toString().includes(NAV)) return;
    const sets: Record<string, Record<string, string>> = {};
    at.walkRules((rule: Rule) => {
      for (const selector of rule.selectors) {
        sets[selector] = {};
        rule.walkDecls((d) => void (sets[selector][d.prop] = d.value));
      }
    });
    found = { minPx: Number(range[1]), maxRem: Number(range[2]), sets };
  });
  return found as { minPx: number; maxRem: number; sets: Record<string, Record<string, string>> } | null;
}

const rule = ownLineRule();
const tabsHaveOwnLine = (windowPx: number, defaultFontPx: number) =>
  !!rule && windowPx >= rule.minPx && windowPx <= rule.maxRem * defaultFontPx;

// Widths of the one-line header, measured in Chrome at a 16px default font. Text,
// padding and gaps are rem; the logo is a 24px picture.
const LOGO_PX = 24;
const ONE_LINE_REM =
  3 + // page padding, both sides
  90.3 / 16 + // "Bain Luck" and its gap
  370 / 16 + // Discover, Sports, Play, Browse, My Stuff
  2 * 0.75 + // gaps in the row
  9 + // the search box at its narrowest
  0.75 +
  45 / 16; // "Sign in"
const oneLineNeedsPx = (defaultFontPx: number) => LOGO_PX + ONE_LINE_REM * defaultFontPx;

describe("#11476: the header has room for every tab at a larger browser default font", () => {
  it("covers no tab at any window width, for the default font sizes a browser offers", () => {
    const covered: string[] = [];
    for (const font of [9, 12, 16, 18, 20, 24, 32]) {
      for (let width = MD_PX; width <= 1600; width += 1) {
        if (!tabsHaveOwnLine(width, font) && oneLineNeedsPx(font) > width) covered.push(`${font}px at ${width}`);
      }
    }
    expect(covered.slice(0, 3)).toEqual([]);
  });

  it("leaves the header as it is at the usual 16px and below", () => {
    for (const font of [9, 12, 16]) {
      for (let width = 320; width <= 1600; width += 1) expect(tabsHaveOwnLine(width, font)).toBe(false);
    }
  });

  it("ends exactly where one line has room again: the md breakpoint at the reader's own size", () => {
    expect(rule?.minPx).toBe(MD_PX);
    expect(tabsHaveOwnLine((MD_PX / 16) * 20 - 2, 20)).toBe(true);
    expect(tabsHaveOwnLine((MD_PX / 16) * 20, 20)).toBe(false);
  });

  it("hits the header as it is drawn: the tabs wrap below the logo and the search box", () => {
    expect(rule?.sets[`header div:has(> ${NAV})`]).toMatchObject({ "flex-wrap": "wrap" });
    expect(rule?.sets[NAV]).toMatchObject({ order: "1", "flex-basis": "100%" });
    expect(rule?.sets[`${NAV} ~ :last-child`]).toMatchObject({ flex: "1 1 0%" });

    expect(renderToStaticMarkup(<DesktopNav />)).toMatch(/^<nav [^>]*aria-label="Main navigation"/);
    // The row holds the tabs directly, and the search box with "Sign in" comes last.
    const header = /<header\b[\s\S]*?<\/header>/.exec(read("app/layout.tsx"))![0];
    expect(header).toMatch(/<div className="flex items-center[^"]*">\s*<Link href="\/"[\s\S]*?<\/Link>\s*<DesktopNav \/>/);
    expect(header).toMatch(/<SearchBar compact \/>\s*<\/div>\s*<UserMenu \/>\s*<\/div>\s*<\/div>\s*<\/div>\s*<\/header>$/);
  });
});
