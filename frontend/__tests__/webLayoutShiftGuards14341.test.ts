import { readFileSync } from "fs";
import { join } from "path";

const FRONTEND = join(__dirname, "..");

describe("#14341 website layout-shift guards (/preferences, /categories/[slug], /search)", () => {
  it("/preferences reserves the Interests sign-in slot while authLoading is true and omits the duplicate second sign-in card", () => {
    const src = readFileSync(join(FRONTEND, "app/preferences/page.tsx"), "utf8");
    expect(src).toContain('data-testid="interests-auth-skeleton"');
    const skeletonIdx = src.indexOf('data-testid="interests-auth-skeleton"');
    const signInIdx = src.indexOf('data-testid="interests-signed-out-prompt"');
    const telemetryIdx = src.indexOf("<TelemetryPreferences />");
    expect(skeletonIdx).toBeGreaterThan(-1);
    expect(signInIdx).toBeGreaterThan(skeletonIdx);
    expect(telemetryIdx).toBeGreaterThan(signInIdx);
    expect(src).not.toContain("Sign in to sync across devices");
  });

  it("/categories/[slug] gives the h1 wrapper min-w-0 flex-1 so header stats do not widen h1", () => {
    const src = readFileSync(join(FRONTEND, "app/categories/[slug]/page.tsx"), "utf8");
    expect(src).toMatch(/<div className="min-w-0 flex-1">\s*<h1/);
  });

  it("/search waits for both suggestionsSettled and shared futures-categories SWR before painting CategoryBrowser", () => {
    const src = readFileSync(join(FRONTEND, "app/search/page.tsx"), "utf8");
    expect(src).toContain('isZeroState ? "futures-categories" : null');
    expect(src).toContain("if (!suggestionsSettled || categoriesLoading)");
    const gateIdx = src.indexOf("if (!suggestionsSettled || categoriesLoading)");
    const browserIdx = src.indexOf("<CategoryBrowser />", gateIdx);
    expect(gateIdx).toBeGreaterThan(-1);
    expect(browserIdx).toBeGreaterThan(gateIdx);
  });
});
