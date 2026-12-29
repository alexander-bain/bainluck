// Today's cards, asked for before the page's own code has loaded (#15273, rulings 915 and 916).
//
// `/guess` is a static page: its HTML arrives fast and says "Loading today's cards…", and the
// request for the cards used to start only once all of the page's code had been fetched and run.
// On a phone that is seconds. A visitor from a paid ad opens straight on card 1, so for them
// those seconds are the wait for the ad's promise.
//
// For a paid ad's link only, a few lines in the page's HTML start the same request at once. The
// page's code takes that answer when it is ready for it, and asks in the usual way if there is
// none or it failed. One request either way: the same address, no credentials, nothing stored.
//
// Easy to undo: take the script out of `app/guess/layout.tsx`.

import { PAID_MEDIUM_SOURCE } from "./adLink";

/** Where the early request waits on `window`. */
export const EARLY_TODAY_PACK_KEY = "__blEarlyTodayPack";

/** An early answer older than this is not used: the page asks again. */
export const EARLY_TODAY_PACK_MAX_AGE_MS = 10_000;

interface EarlyTodayPack {
  at: number;
  response: Promise<Response>;
}

/**
 * The lines that go in the page's HTML. Plain old JavaScript in a string: it runs before any of
 * the site's code, on `/guess` itself only, and only for a plain paid-ad link (no group, no day,
 * no `#` link to an older set), which is what `GuessPageClient` opens on card 1.
 */
export function earlyTodayPackScript(apiBase: string): string {
  const url = `${apiBase.replace(/\/+$/, "")}/api/guess/today`;
  return (
    "(function(){try{" +
    'if(location.pathname.replace(/\\/+$/,"")!=="/guess"||location.hash)return;' +
    "var q=new URLSearchParams(location.search);" +
    'if(q.get("group")||q.get("day"))return;' +
    `if(!new RegExp(${JSON.stringify(PAID_MEDIUM_SOURCE)},"i").test((q.get("utm_medium")||"").trim()))return;` +
    `var p=fetch(${JSON.stringify(url)},{cache:"no-store"});` +
    "p.catch(function(){});" +
    `window[${JSON.stringify(EARLY_TODAY_PACK_KEY)}]={at:Date.now(),response:p};` +
    "}catch(e){}})();"
  );
}

/** The early request, once. Null when there is none, it was already taken, or it is too old. */
export function takeEarlyTodayPack(now: number = Date.now()): Promise<Response> | null {
  if (typeof window === "undefined") return null;
  const holder = window as unknown as Record<string, EarlyTodayPack | undefined>;
  const early = holder[EARLY_TODAY_PACK_KEY];
  if (!early) return null;
  delete holder[EARLY_TODAY_PACK_KEY];
  if (typeof early.at !== "number" || !early.response || typeof early.response.then !== "function") return null;
  const age = now - early.at;
  if (age < 0 || age > EARLY_TODAY_PACK_MAX_AGE_MS) return null;
  return early.response;
}

function abortError(): Error {
  if (typeof DOMException === "function") return new DOMException("The operation was aborted.", "AbortError");
  const err = new Error("The operation was aborted.");
  err.name = "AbortError";
  return err;
}

/**
 * The early answer if it is a good one, or null to ask in the usual way: none was started, it
 * failed, or the server said no. Stops waiting when `signal` does, the way `fetch` would.
 */
export async function earlyTodayPackResponse(signal?: AbortSignal, now: number = Date.now()): Promise<Response | null> {
  const early = takeEarlyTodayPack(now);
  if (!early) return null;
  if (signal?.aborted) throw abortError();
  let stop: (() => void) | null = null;
  const stopped = new Promise<never>((_, reject) => {
    stop = () => reject(abortError());
    signal?.addEventListener("abort", stop, { once: true });
  });
  try {
    const res = await Promise.race([early, stopped]);
    return res && res.ok ? res : null;
  } catch (err) {
    if (signal?.aborted) throw err;
    return null;
  } finally {
    if (stop) signal?.removeEventListener("abort", stop);
  }
}
