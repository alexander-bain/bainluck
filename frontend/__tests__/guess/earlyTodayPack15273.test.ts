/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("next/navigation", () => ({ usePathname: () => "/guess" }));

import GuessLayout from "@/app/guess/layout";
import { API_URL } from "@/lib/api";
import { fetchTodayPack } from "@/lib/guess/api";
import { isPaidAdLink } from "@/lib/guess/adLink";
import {
  EARLY_TODAY_PACK_KEY,
  EARLY_TODAY_PACK_MAX_AGE_MS,
  earlyTodayPackAnswer,
  earlyTodayPackScript,
  takeEarlyTodayPack,
} from "@/lib/guess/earlyTodayPack";
import { GUESS_PACK } from "@/lib/guess/pack";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const API = "https://api.example.test";
const DAY = "2025-11-18";
const BODY = { day: DAY, today_day: DAY, is_today: true, edition_code: "zz", pack: { ...GUESS_PACK, id: DAY } };

function reply(status: number, body: unknown): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as unknown as Response;
}

type Holder = Record<string, { at: number; response: Promise<Response>; abort?: () => void } | undefined>;
const holder = () => window as unknown as Holder;

/** Run the page's few lines as the browser would, at an address, and say what they asked for. */
function runScriptAt(address: string, fetchImpl?: jest.Mock): { asked: unknown[][]; window: Record<string, unknown> } {
  const url = new URL(address, "https://www.example.test");
  const fake: Record<string, unknown> = {};
  const fetchSpy = fetchImpl ?? jest.fn(() => Promise.resolve(reply(200, BODY)));
  // eslint-disable-next-line no-new-func
  new Function("location", "window", "fetch", "URLSearchParams", earlyTodayPackScript(`${API}/`))(
    { pathname: url.pathname, search: url.search, hash: url.hash },
    fake,
    fetchSpy,
    URLSearchParams,
  );
  return { asked: fetchSpy.mock.calls, window: fake };
}

describe("#15273: a paid ad's link asks for today's cards before the page's code has loaded", () => {
  const realFetch = globalThis.fetch;
  afterEach(() => {
    globalThis.fetch = realFetch;
    delete holder()[EARLY_TODAY_PACK_KEY];
  });

  test.each([
    "/guess?utm_source=meta&utm_medium=paid&utm_campaign=made_up&utm_content=ad1",
    "/guess?utm_source=meta&utm_medium=paid_social&utm_campaign=made_up",
    "/guess?utm_medium=PAID-social",
    "/guess/?utm_medium=paid",
    "/guess?utm_medium=%20paid%20",
  ])("asks at once for %s", (address) => {
    const { asked, window: w } = runScriptAt(address);
    expect(asked).toHaveLength(1);
    const [url, init] = asked[0] as [string, { cache: string; signal: AbortSignal }];
    expect(url).toBe(`${API}/api/guess/today`);
    expect(init.cache).toBe("no-store");
    const kept = w[EARLY_TODAY_PACK_KEY] as { at: number; response: Promise<Response>; abort: () => void };
    expect(typeof kept.at).toBe("number");
    expect(typeof kept.response.then).toBe("function");
    // The request can be cancelled, body and all, by the page that takes it.
    expect(init.signal.aborted).toBe(false);
    kept.abort();
    expect(init.signal.aborted).toBe(true);
  });

  it("still asks in a browser that cannot cancel a request, and its cancel does nothing", () => {
    const fetchSpy = jest.fn((...args: unknown[]) => {
      void args;
      return Promise.resolve(reply(200, BODY));
    });
    const fake: Record<string, unknown> = {};
    // eslint-disable-next-line no-new-func
    new Function("location", "window", "fetch", "URLSearchParams", "AbortController", earlyTodayPackScript(API))(
      { pathname: "/guess", search: "?utm_medium=paid", hash: "" },
      fake,
      fetchSpy,
      URLSearchParams,
      undefined,
    );
    expect(fetchSpy.mock.calls).toEqual([[`${API}/api/guess/today`, { cache: "no-store" }]]);
    expect(() => (fake[EARLY_TODAY_PACK_KEY] as { abort: () => void }).abort()).not.toThrow();
  });

  test.each([
    ["a plain visit", "/guess"],
    ["Play", "/guess?from=start"],
    ["a friend's link", "/guess?utm_source=friend&utm_medium=social"],
    ["an ad's tags without the paid medium", "/guess?utm_source=meta&utm_campaign=made_up&utm_content=ad1"],
    ["a medium that only starts like it", "/guess?utm_medium=paidish"],
    ["a group link from an ad", "/guess?utm_medium=paid&group=grpmadeup1"],
    ["an earlier day", "/guess?utm_medium=paid&day=2025-11-17"],
    ["a link to an older set", "/guess?utm_medium=paid#g=abc"],
    ["the start page", "/guess/start?utm_medium=paid"],
    ["another game", "/guess/rodeo?utm_medium=paid"],
    ["another page", "/sports?utm_medium=paid"],
  ])("asks for nothing on %s", (_name, address) => {
    const { asked, window: w } = runScriptAt(address);
    expect(asked).toEqual([]);
    expect(w[EARLY_TODAY_PACK_KEY]).toBeUndefined();
  });

  test.each([
    "/guess?utm_source=meta&utm_medium=paid&utm_campaign=made_up&utm_content=ad1",
    "/guess?utm_medium=paid_social",
    "/guess?utm_medium=PAID-social",
    "/guess?utm_medium=paidish",
    "/guess?utm_medium=unpaid",
    "/guess?utm_source=meta",
    "/guess",
  ])("agrees with the page's own test of a paid link for %s", (address) => {
    const url = new URL(address, "https://www.example.test");
    expect(runScriptAt(address).asked.length === 1).toBe(isPaidAdLink(url.searchParams));
  });

  it("never throws, and leaves no unhandled failure behind, when the request fails", async () => {
    const failing = jest.fn(() => Promise.reject(new Error("offline")));
    const { window: w } = runScriptAt("/guess?utm_medium=paid", failing);
    const kept = w[EARLY_TODAY_PACK_KEY] as { response: Promise<Response> };
    await expect(kept.response).rejects.toThrow("offline");
    const throwing = jest.fn(() => {
      throw new Error("no fetch here");
    });
    expect(() => runScriptAt("/guess?utm_medium=paid", throwing)).not.toThrow();
  });

  it("handles its own request's failure, so a page that never takes it logs no unhandled error", () => {
    const handled = jest.fn();
    const request = { then: jest.fn(), catch: handled };
    const { window: w } = runScriptAt("/guess?utm_medium=paid", jest.fn(() => request));
    expect(handled).toHaveBeenCalledTimes(1);
    expect(typeof handled.mock.calls[0][0]).toBe("function");
    // What the page takes is the request itself, not the handled copy.
    expect((w[EARLY_TODAY_PACK_KEY] as { response: unknown }).response).toBe(request);
  });

  it("is in the game's pages, ahead of the page itself", async () => {
    const host = document.body.appendChild(document.createElement("div"));
    const root = createRoot(host);
    await act(async () => root.render(React.createElement(GuessLayout, null, React.createElement("main", null, "the page"))));
    const script = host.querySelector("script");
    expect(script?.innerHTML).toBe(earlyTodayPackScript(API_URL));
    const main = host.querySelector("main");
    expect(main?.textContent).toBe("the page");
    expect(script!.compareDocumentPosition(main!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    await act(async () => root.unmount());
    host.remove();
  });

  it("is taken once, and not when it is old", () => {
    const now = 1_000_000;
    const response = Promise.resolve(reply(200, BODY));
    holder()[EARLY_TODAY_PACK_KEY] = { at: now, response };
    expect(takeEarlyTodayPack(now + 50)?.response).toBe(response);
    expect(takeEarlyTodayPack(now + 60)).toBeNull();

    holder()[EARLY_TODAY_PACK_KEY] = { at: now, response };
    expect(takeEarlyTodayPack(now + EARLY_TODAY_PACK_MAX_AGE_MS)?.response).toBe(response);
    holder()[EARLY_TODAY_PACK_KEY] = { at: now, response };
    expect(takeEarlyTodayPack(now + EARLY_TODAY_PACK_MAX_AGE_MS + 1)).toBeNull();
    expect(holder()[EARLY_TODAY_PACK_KEY]).toBeUndefined();
    // A clock that went backwards is not trusted either.
    holder()[EARLY_TODAY_PACK_KEY] = { at: now, response };
    expect(takeEarlyTodayPack(now - 1)).toBeNull();
    // Something else under that name is not a request.
    (holder() as Record<string, unknown>)[EARLY_TODAY_PACK_KEY] = { at: now, response: "no" };
    expect(takeEarlyTodayPack(now)).toBeNull();
  });

  it("the page uses the early answer and asks for nothing more", async () => {
    globalThis.fetch = jest.fn(async () => reply(500, {})) as unknown as typeof fetch;
    holder()[EARLY_TODAY_PACK_KEY] = { at: Date.now(), response: Promise.resolve(reply(200, BODY)) };
    const resp = await fetchTodayPack(null);
    expect(resp.pack.id).toBe(DAY);
    expect(globalThis.fetch).not.toHaveBeenCalled();
    // The next ask is the usual one.
    globalThis.fetch = jest.fn(async () => reply(200, BODY)) as unknown as typeof fetch;
    await fetchTodayPack(null);
    expect(globalThis.fetch).toHaveBeenCalledTimes(1);
  });

  test.each([
    ["failed", () => Promise.reject(new Error("offline"))],
    ["was refused by the server", () => Promise.resolve(reply(503, { detail: "busy" }))],
  ])("the page asks in the usual way when the early request %s", async (_name, early) => {
    const usual = jest.fn(async (input: unknown, init?: { cache?: string }) => {
      void input;
      void init;
      return reply(200, BODY);
    });
    globalThis.fetch = usual as unknown as typeof fetch;
    const response = early();
    response.catch(() => {});
    holder()[EARLY_TODAY_PACK_KEY] = { at: Date.now(), response };
    const resp = await fetchTodayPack(null);
    expect(resp.pack.id).toBe(DAY);
    expect(usual).toHaveBeenCalledTimes(1);
    expect(String(usual.mock.calls[0][0])).toContain("/api/guess/today");
  });

  it("an earlier day never takes today's early answer", async () => {
    const usual = jest.fn(async () => reply(200, BODY));
    globalThis.fetch = usual as unknown as typeof fetch;
    holder()[EARLY_TODAY_PACK_KEY] = { at: Date.now(), response: Promise.resolve(reply(200, BODY)) };
    await fetchTodayPack("2025-11-17");
    expect(usual).toHaveBeenCalledTimes(1);
    expect(String((usual.mock.calls[0] as unknown[])[0])).toContain("day=2025-11-17");
    expect(holder()[EARLY_TODAY_PACK_KEY]).toBeDefined();
  });

  it("stops waiting when the page gives up, the way a request would", async () => {
    const never = new Promise<Response>(() => {});
    const cancel = jest.fn();
    holder()[EARLY_TODAY_PACK_KEY] = { at: Date.now(), response: never, abort: cancel };
    const gaveUp = new AbortController();
    const waiting = earlyTodayPackAnswer(gaveUp.signal);
    expect(cancel).not.toHaveBeenCalled();
    gaveUp.abort();
    await expect(waiting).rejects.toMatchObject({ name: "AbortError" });
    // The request behind it is cancelled too, once.
    expect(cancel).toHaveBeenCalledTimes(1);

    // Already given up before it was asked.
    holder()[EARLY_TODAY_PACK_KEY] = { at: Date.now(), response: never, abort: cancel };
    await expect(earlyTodayPackAnswer(gaveUp.signal)).rejects.toMatchObject({ name: "AbortError" });
    expect(cancel).toHaveBeenCalledTimes(2);
    // With nothing started there is nothing to wait for, given up or not.
    await expect(earlyTodayPackAnswer(gaveUp.signal)).resolves.toBeNull();
    // A cancel that itself fails is no reason to fail differently.
    holder()[EARLY_TODAY_PACK_KEY] = {
      at: Date.now(),
      response: never,
      abort: () => {
        throw new Error("cannot cancel");
      },
    };
    await expect(earlyTodayPackAnswer(gaveUp.signal)).rejects.toMatchObject({ name: "AbortError" });
  });

  it("gives up on a body that stalls after its headers came, and a late body changes nothing", async () => {
    let release: (body: unknown) => void = () => {};
    const body = new Promise<unknown>((resolve) => {
      release = resolve;
    });
    const stalled = { ok: true, status: 200, json: () => body } as unknown as Response;
    const cancel = jest.fn();
    const usual = jest.fn(async () => reply(200, BODY));
    globalThis.fetch = usual as unknown as typeof fetch;
    holder()[EARLY_TODAY_PACK_KEY] = { at: Date.now(), response: Promise.resolve(stalled), abort: cancel };

    const gaveUp = new AbortController();
    let outcome: unknown = "waiting";
    const asking = fetchTodayPack(null, gaveUp.signal).then(
      (resp) => {
        outcome = resp;
      },
      (err: unknown) => {
        outcome = err;
      },
    );
    // Headers are in, the body is not: still waiting, and nothing else was asked.
    for (let i = 0; i < 10; i++) await Promise.resolve();
    expect(outcome).toBe("waiting");
    expect(usual).not.toHaveBeenCalled();

    gaveUp.abort();
    await asking;
    expect(outcome).toMatchObject({ name: "AbortError" });
    expect(cancel).toHaveBeenCalledTimes(1);
    expect(usual).not.toHaveBeenCalled();

    // The body arrives after all: nobody is listening.
    release(BODY);
    for (let i = 0; i < 10; i++) await Promise.resolve();
    expect(outcome).toMatchObject({ name: "AbortError" });
    expect(usual).not.toHaveBeenCalled();

    // The retry asks in the usual way, once: the early answer is not kept for it.
    const again = await fetchTodayPack(null, new AbortController().signal);
    expect(again.pack.id).toBe(DAY);
    expect(usual).toHaveBeenCalledTimes(1);
  });

  test.each([
    ["its body is not JSON", { ok: true, status: 200, json: () => Promise.reject(new SyntaxError("Unexpected token")) }],
    ["it has no cards in it", { ok: true, status: 200, json: async () => ({ day: DAY, pack: { id: DAY, cards: [] } }) }],
    ["it is empty", { ok: true, status: 200, json: async () => null }],
  ])("the page asks in the usual way when the early answer came but %s", async (_name, early) => {
    const usual = jest.fn(async () => reply(200, BODY));
    globalThis.fetch = usual as unknown as typeof fetch;
    holder()[EARLY_TODAY_PACK_KEY] = { at: Date.now(), response: Promise.resolve(early as unknown as Response) };
    const resp = await fetchTodayPack(null);
    expect(resp.pack.id).toBe(DAY);
    expect(usual).toHaveBeenCalledTimes(1);
  });

  it("reads the early answer whole: the body, not only the headers", async () => {
    holder()[EARLY_TODAY_PACK_KEY] = { at: Date.now(), response: Promise.resolve(reply(200, BODY)) };
    await expect(earlyTodayPackAnswer()).resolves.toEqual(BODY);
    holder()[EARLY_TODAY_PACK_KEY] = { at: Date.now(), response: Promise.resolve(reply(503, { detail: "busy" })) };
    await expect(earlyTodayPackAnswer()).resolves.toBeNull();
  });
});
