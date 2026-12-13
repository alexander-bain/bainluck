import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import * as fs from "fs";
import * as path from "path";

let mockPathname = "/";
const mockTrack = jest.fn();

jest.mock("next/navigation", () => ({
  usePathname: () => mockPathname,
}));

jest.mock("@/components/Analytics", () => ({
  useAnalyticsContext: () => ({ track: mockTrack }),
}));

import DesktopNav from "@/components/DesktopNav";
import BottomNav from "@/components/BottomNav";

const FRONTEND_ROOT = path.join(__dirname, "..", "..");

describe("Decision 624: A — Play nav link in DesktopNav and BottomNav", () => {
  beforeEach(() => {
    mockPathname = "/";
    mockTrack.mockReset();
  });

  it("DesktopNav includes Play linking to /guess/start by default (Call 208) and highlights when on /guess", () => {
    const idleHtml = renderToStaticMarkup(<DesktopNav />);
    expect(idleHtml).toContain('href="/guess/start"');
    expect(idleHtml).toContain(">Play<");

    mockPathname = "/guess";
    const activeHtml = renderToStaticMarkup(<DesktopNav />);
    expect(activeHtml).toMatch(
      /class="[^"]*text-accent-brand[^"]*"[^>]*href="\/guess\/start"[^>]*>Play</,
    );
  });

  it("BottomNav includes Play linking to /guess/start by default (Call 208) with aria-label and active state", () => {
    const idleHtml = renderToStaticMarkup(<BottomNav />);
    expect(idleHtml).toContain('href="/guess/start"');
    expect(idleHtml).toContain('aria-label="Play"');
    expect(idleHtml).toContain(">Play<");

    mockPathname = "/guess";
    const activeHtml = renderToStaticMarkup(<BottomNav />);
    expect(activeHtml).toMatch(
      /aria-current="page"[^>]*aria-label="Play"[^>]*href="\/guess\/start"[^>]*>/,
    );
  });

  it("keeps /guess noindex and out of sitemap while adding the nav link", () => {
    const layoutSource = fs.readFileSync(
      path.join(FRONTEND_ROOT, "app/guess/layout.tsx"),
      "utf8",
    );
    expect(layoutSource).toMatch(/robots:\s*\{\s*index:\s*false,\s*follow:\s*false\s*\}/);

    // eslint-disable-next-line @typescript-eslint/no-var-requires
    const sitemapFn = require("@/app/sitemap").default as () => Array<{ url: string }>;
    const urls = sitemapFn().map((entry) => entry.url);
    expect(urls.some((u) => u.endsWith("/guess"))).toBe(false);
  });
});
