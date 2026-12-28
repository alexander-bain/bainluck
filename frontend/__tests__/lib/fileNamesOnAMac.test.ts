/**
 * A Mac's disk does not tell upper from lower case. With `TowardChecks.tsx` beside
 * `towardChecks.ts`, `./TowardChecks` opened the wrong one there: types and tests broke on
 * every Mac, while Linux and the hosted checks were fine. So no folder may hold two names
 * that differ only by case, whatever comes after the dot.
 */
import { readdirSync } from "node:fs";
import { join } from "node:path";

const ROOT = join(__dirname, "../..");
const FOLDERS = ["app", "components", "hooks", "lib", "__tests__", "e2e"];

/** What an import calls a file: `towardChecks` for `towardChecks.ts` and for `towardChecks.d.ts`. */
const imported = (name: string) => name.replace(/(\.d)?\.(tsx?|jsx?|mjs|cjs|json)$/, "");

function clashes(names: string[]): string[] {
  const seen = new Map<string, string>();
  const found: string[] = [];
  for (const name of names.map(imported)) {
    const other = seen.get(name.toLowerCase());
    if (other === undefined) seen.set(name.toLowerCase(), name);
    else if (other !== name) found.push(`${other} and ${name}`);
  }
  return found;
}

function inFolder(folder: string): string[] {
  const entries = readdirSync(join(ROOT, folder), { withFileTypes: true }).filter((entry) => entry.name !== "node_modules");
  return [
    ...clashes(entries.map((entry) => entry.name)).map((pair) => `${folder}: ${pair}`),
    ...entries.filter((entry) => entry.isDirectory()).flatMap((entry) => inFolder(`${folder}/${entry.name}`)),
  ];
}

test("no folder holds two names that a Mac cannot tell apart", () => {
  expect(FOLDERS.flatMap(inFolder)).toEqual([]);
});

test("it sees such a pair, and lets a script keep its types beside it", () => {
  expect(clashes(["TowardChecks.tsx", "page.tsx", "towardChecks.ts"])).toEqual(["TowardChecks and towardChecks"]);
  expect(clashes(["journey.js", "journey.d.ts"])).toEqual([]);
});
