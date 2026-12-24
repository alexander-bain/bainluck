/**
 * Overview and Pairs ask for the admin's view of Discover. The credential goes in the
 * request header: an address is kept in browser history, server logs and error reports,
 * and the server stopped accepting `?secret=` long ago.
 */
import fs from "node:fs";
import path from "node:path";

import * as discoverApi from "@/components/admin/discover/api";

const SECRET = "made-up-admin-secret";
const realFetch = global.fetch;
const calls: Array<{ url: URL; credential: string | null }> = [];

/** Answers the way the server does: the header opens the door, the address never does. */
beforeEach(() => {
  calls.length = 0;
  global.fetch = (async (url: string, init?: RequestInit) => {
    const credential = new Headers(init?.headers).get("Authorization");
    calls.push({ url: new URL(url), credential });
    return credential === `Bearer ${SECRET}`
      ? new Response('{"debug_items":[]}')
      : new Response('{"detail":"Admin access required"}', { status: 403 });
  }) as typeof fetch;
});
afterEach(() => {
  global.fetch = realFetch;
});

it("Overview and Pairs are let in, and ask for the same feed as before", async () => {
  await expect(discoverApi.fetchDiscoverDebug(SECRET)).resolves.toEqual({ debug_items: [] });
  expect(calls[0].url.pathname).toBe("/api/feed");
  expect(Object.fromEntries(calls[0].url.searchParams)).toEqual({
    limit: "50",
    include_events: "false",
    include_futures: "true",
    event_pct: "0.15",
    debug: "true",
    debug_ground_truth: "false",
  });
});

const everyCall = Object.entries(discoverApi) as unknown as Array<
  [string, (...args: unknown[]) => Promise<unknown>]
>;

it.each(everyCall)("%s sends the credential in the header only", async (_name, call) => {
  await call(SECRET, "7", {});
  expect(calls).toHaveLength(1);
  expect(calls[0].url.href).not.toContain(SECRET);
  expect(calls[0].credential).toBe(`Bearer ${SECRET}`);
});

/** A credential as a key in `URLSearchParams`, or written into an address. */
const NAME = "(?:\\w*[sS]ecret|\\w*[tT]oken|password)";
const IN_AN_ADDRESS = new RegExp(
  [
    `new URLSearchParams\\(\\{(?:[^}]*?,)?\\s*["']?${NAME}["']?\\s*[,:}]`,
    `\\w*[pP]arams\\.(?:set|append)\\(\\s*["']${NAME}["']`,
    `[?&]${NAME}=(?:\\$\\{|["']\\s*\\+)`,
  ].join("|"),
);

it("no page, component or helper writes a credential into an address", () => {
  const root = path.join(__dirname, "../..");
  const files = ["app", "components", "hooks", "lib"].flatMap((dir) =>
    fs
      .readdirSync(path.join(root, dir), { recursive: true, encoding: "utf8" })
      .filter((file) => /\.tsx?$/.test(file))
      .map((file) => path.join(dir, file)),
  );
  expect(files.length).toBeGreaterThan(500);
  expect(files.filter((file) => IN_AN_ADDRESS.test(fs.readFileSync(path.join(root, file), "utf8")))).toEqual([]);
});

it.each([
  ['new URLSearchParams({ limit: "5", secret })', true],
  ["new URLSearchParams({ token: value })", true],
  ['params.set("secret", secret)', true],
  ["searchParams.append('id_token', value)", true],
  ["`/api/feed?limit=5&secret=${secret}`", true],
  ['"/api/feed?secret=" + secret', true],
  ['new URLSearchParams({ limit: "5" }), secret', false],
  ["// the old `?secret=` form was removed", false],
])("the scan reads %s correctly", (line, wrong) => {
  expect(IN_AN_ADDRESS.test(line)).toBe(wrong);
});
