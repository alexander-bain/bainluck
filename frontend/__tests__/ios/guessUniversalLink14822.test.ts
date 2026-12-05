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
  test("apple-app-site-association includes /guess and /guess?* while preserving existing paths", () => {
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
        "/guess?*",
      ])
    );
  });

  test("next.config.mjs serves apple-app-site-association with application/json", () => {
    const nextConfig = fs.readFileSync(NEXT_CONFIG_PATH, "utf-8");
    expect(nextConfig).toMatch(
      /source:\s*"\/\.well-known\/apple-app-site-association"[\s\S]{0,200}?"Content-Type"[\s\S]{0,80}?"application\/json"/
    );
  });
});
