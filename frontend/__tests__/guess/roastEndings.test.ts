import fs from "fs";
import path from "path";

// The owner, Dec 2 2026: a roast that ends with what the world said is not
// funny. Never end that way. The card's reveal already prints the world's
// number above the line, so the line's last words are its own.
const ENDS_ON_WORLD = /\bworld\s+sa(?:ys|id)\b[^.!?]*[.!?]?\s*$/i;
const ROAST = /"roast(?:High|Low)":\s*"([^"\n]*)"/g;

function roastLines(file: string): string[] {
  const text = fs.readFileSync(file, "utf8");
  return Array.from(text.matchAll(ROAST), (match) => match[1]);
}

describe("a roast never ends on what the world says", () => {
  const frontend = path.resolve(__dirname, "..", "..");
  const files = [
    path.join(frontend, "lib", "guess", "pack.ts"),
    path.join(frontend, "lib", "guess", "packC1.ts"),
    path.resolve(frontend, "..", "backend", "data", "guess", "daily_schedule.json"),
  ];

  it.each(files)("%s", (file) => {
    const lines = roastLines(file);
    expect(lines.length).toBeGreaterThan(0);
    expect(lines.filter((line) => ENDS_ON_WORLD.test(line))).toEqual([]);
  });
});
