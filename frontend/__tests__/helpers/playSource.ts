import fs from "fs";
import path from "path";

const ROOT = path.resolve(__dirname, "../..");
const read = (file: string) => fs.readFileSync(path.join(ROOT, file), "utf8");

/**
 * A Play screen's own file and every file in `app/guess/` it is made of, found by following
 * its imports. A test about the words or the look of a whole game reads all of these, so a
 * piece moved to a file of its own is still read.
 */
export function playFiles(start: string): string[] {
  const found = new Set<string>();
  const visit = (file: string) => {
    if (found.has(file)) return;
    found.add(file);
    for (const [, from] of read(file).matchAll(/ from "(\.\.?\/[^"]+)"/g)) {
      const base = path.join(path.dirname(file), from);
      const next = [`${base}.tsx`, `${base}.ts`].find((name) => fs.existsSync(path.join(ROOT, name)));
      if (next?.startsWith("app/guess/")) visit(next);
    }
  };
  visit(start);
  return [...found].sort();
}

export const playSource = (start: string): string => playFiles(start).map(read).join("\n");
