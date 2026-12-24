/**
 * Overview and Pairs ask for the admin's view of Discover. The credential goes in the
 * request header: an address is kept in browser history, server logs and error reports,
 * and the server stopped accepting `?secret=` long ago.
 */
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
