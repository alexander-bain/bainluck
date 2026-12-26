import fs from "fs";
import path from "path";

const FRONTEND_ROOT = path.resolve(__dirname, "..", "..");
const AASA_PATH = path.join(
  FRONTEND_ROOT,
  "public",
  ".well-known",
  "apple-app-site-association"
);
const NEXT_CONFIG_PATH = path.join(FRONTEND_ROOT, "next.config.mjs");

describe("#14822 C1: /guess universal link association", () => {
  test("apple-app-site-association includes /guess and excludes /guess?* and image routes", () => {
    const raw = fs.readFileSync(AASA_PATH, "utf-8");
    const parsed = JSON.parse(raw);

    const details = parsed?.applinks?.details;
    expect(Array.isArray(details)).toBe(true);
    expect(details.length).toBeGreaterThan(0);

    const paths: string[] = details[0].paths;
    expect(paths).toEqual(
      expect.arrayContaining([
        "/events/*",
        "/futures/*",
        "/ei/hall-of-fame",
        "/search",
        "/search?*",
        "/my-stuff",
        "/preferences",
        "/guess",
      ])
    );
    expect(paths).not.toContain("/guess?*");

    // Apple matches AASA paths only against URL path (? matches any single char, * matches 0+ chars)
    const regexes = paths.map((pattern) => {
      const escaped = pattern
        .replace(/[.+^${}()|[\]\\]/g, "\\$&")
        .replace(/\*/g, ".*")
        .replace(/\?/g, ".");
      return new RegExp(`^${escaped}$`);
    });
    expect(regexes.some((re) => re.test("/guess"))).toBe(true);
    expect(regexes.some((re) => re.test("/guess/share-image"))).toBe(false);
    expect(regexes.some((re) => re.test("/guess/opengraph-image"))).toBe(false);
  });

  test("next.config.mjs serves apple-app-site-association with application/json", () => {
    const nextConfig = fs.readFileSync(NEXT_CONFIG_PATH, "utf-8");
    expect(nextConfig).toMatch(
      /source:\s*"\/\.well-known\/apple-app-site-association"[\s\S]{0,200}?"Content-Type"[\s\S]{0,80}?"application\/json"/
    );
  });
});
