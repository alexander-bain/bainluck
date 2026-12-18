/**
 * Guard against Discover first-paint horizontal overflow on 390px viewports.
 *
 * When `showSwipeHint` mounts `animate-peek-right` (`translateX(30px)` with
 * cubic-bezier overshoot), the Discover root wrapper and `<main>` must carry
 * `overflow-x-clip` so the animated first card never widens `documentElement`
 * or the bottom navigation bar past 390px (without breaking sticky headers).
 */
import fs from "fs";
import path from "path";

const DISCOVER_PAGE = fs.readFileSync(
  path.join(process.cwd(), "app/discover/page.tsx"),
  "utf8",
);

describe("Discover 390px horizontal overflow guard", () => {
  it("clips peek-right horizontal translation on the Discover root and main containers", () => {
    expect(DISCOVER_PAGE).toContain(
      '<div className="min-h-screen bg-surface-deep overflow-x-clip">',
    );
    expect(DISCOVER_PAGE).toContain(
      '<main className="max-w-content mx-auto px-4 py-4 overflow-x-clip">',
    );
  });
});
