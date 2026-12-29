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
// The page gives up on a request after eight seconds and offers a retry. That deadline holds for
// the early answer through its last byte: an answer whose headers came but whose body stalls is
// given up like any other, the request behind it is cancelled, and whatever arrives later changes
// nothing.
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
  /** Cancels the request, body and all. A browser without `AbortController` leaves it out. */
  abort?: () => void;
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
    'var c=typeof AbortController==="function"?new AbortController():null;' +
    `var p=fetch(${JSON.stringify(url)},c?{cache:"no-store",signal:c.signal}:{cache:"no-store"});` +
    "p.catch(function(){});" +
    `window[${JSON.stringify(EARLY_TODAY_PACK_KEY)}]={at:Date.now(),response:p,abort:function(){if(c)c.abort();}};` +
    "}catch(e){}})();"
  );
}

/** The early request, once. Null when there is none, it was already taken, or it is too old. */
export function takeEarlyTodayPack(now: number = Date.now()): EarlyTodayPack | null {
  if (typeof window === "undefined") return null;
  const holder = window as unknown as Record<string, EarlyTodayPack | undefined>;
  const early = holder[EARLY_TODAY_PACK_KEY];
  if (!early) return null;
  delete holder[EARLY_TODAY_PACK_KEY];
  if (typeof early.at !== "number" || !early.response || typeof early.response.then !== "function") return null;
  const age = now - early.at;
  if (age < 0 || age > EARLY_TODAY_PACK_MAX_AGE_MS) return null;
  return early;
}

function abortError(): Error {
  if (typeof DOMException === "function") return new DOMException("The operation was aborted.", "AbortError");
  const err = new Error("The operation was aborted.");
  err.name = "AbortError";
  return err;
}

/**
 * What the early request answered, read to the end, or null to ask in the usual way: none was
 * started, it failed, the server said no, or what came was not JSON.
 *
 * Stops waiting when `signal` does, the way `fetch` would, whether the headers or the body are
 * what is late, and cancels the request then. What arrives after that is read by nobody.
 */
export async function earlyTodayPackAnswer(signal?: AbortSignal, now: number = Date.now()): Promise<unknown | null> {
  const early = takeEarlyTodayPack(now);
  if (!early) return null;
  const cancel = () => {
    try {
      early.abort?.();
    } catch {
      // Cancelling is a kindness to the phone's connection, never a reason to fail.
    }
  };
  if (signal?.aborted) {
    cancel();
    throw abortError();
  }
  let stop: (() => void) | null = null;
  const stopped = new Promise<never>((_, reject) => {
    stop = () => reject(abortError());
    signal?.addEventListener("abort", stop, { once: true });
  });
  // Headers and body together: the wait below covers both.
  const whole = early.response.then((res) => (res && res.ok ? (res.json() as Promise<unknown>) : null));
  whole.catch(() => undefined);
  try {
    const answer = await Promise.race([whole, stopped]);
    return answer ?? null;
  } catch {
    // Given up: stop the request too. Anything else that went wrong is a reason to ask again.
    if (signal?.aborted) {
      cancel();
      throw abortError();
    }
    return null;
  } finally {
    if (stop) signal?.removeEventListener("abort", stop);
  }
}
