/** @jest-environment jsdom */

import fs from "fs";
import path from "path";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import useSWR, { mutate } from "swr";
import EventOpenIntent from "@/components/event/EventOpenIntent";
import SWRProvider from "@/components/SWRProvider";
import { fetchFuturesMarket } from "@/lib/api";
import { EVENT_BOOT_GLOBAL } from "@/lib/event/detailBoot";
import { VERIFIED_TITLE } from "@/lib/verifiedTitleDetail";

/** Made-up times: the server answers in 300 ms, the page's code and route take 400 ms. */
const ANSWER_MS = 300;
const ROUTE_MS = 400;

let root: Root;
let host: HTMLDivElement;
let asked: string[];
/** How many of the next reads the server refuses. */
let refusals: number;
const realFetch = global.fetch;
const stay = (e: Event) => e.preventDefault();

/** The market page's own first read, as `app/futures/[id]/page.tsx` makes it (held below). */
function MarketPage({ marketId }: { marketId: number }) {
  const { data, error } = useSWR(
    ["futures-market", marketId, VERIFIED_TITLE],
    () => fetchFuturesMarket(marketId, { representation: VERIFIED_TITLE }),
    { refreshInterval: 0, keepPreviousData: true, revalidateOnFocus: false, revalidateOnReconnect: false },
  );
  return <h1>{data ? data.name : error ? "Retry" : "Loading"}</h1>;
}
const Site = ({ open }: { open: number | null }) => (
  <>
    <EventOpenIntent />
    <SWRProvider>{open ? <MarketPage key={open} marketId={open} /> : null}</SWRProvider>
  </>
);
const wait = (ms: number) => act(async () => { await jest.advanceTimersByTimeAsync(ms); });
const show = (open: number | null) => act(async () => root.render(<Site open={open} />));
const reads = () => asked.filter((url) => url.includes("/api/futures/"));

beforeEach(async () => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  jest.useFakeTimers({ now: new Date("2026-06-01T12:00:00Z") });
  delete (globalThis as Record<string, unknown>)[EVENT_BOOT_GLOBAL];
  asked = [];
  refusals = 0;
  global.fetch = jest.fn((url: string) => {
    asked.push(url);
    const id = Number(/futures\/(\d+)/.exec(url)?.[1] ?? 0);
    const body = { id, name: `Market ${id}, read ${reads().length}`, outcomes: [] };
    const ok = refusals-- <= 0;
    const answer = { ok, status: ok ? 200 : 503, headers: { get: () => null }, json: async () => (ok ? body : { detail: "busy" }) };
    return new Promise((resolve) => setTimeout(() => resolve(answer), ANSWER_MS));
  }) as unknown as typeof fetch;
  document.body.innerHTML = `
    <a id="market" href="/futures/61"><b>A pie contest</b><button id="pin">Pin</button></a>
    <a id="other" href="/futures/62">Another</a>
    <a id="tab" href="/futures/63" target="_blank">New tab</a>
    <a id="game" href="/events/71">A game</a>
    <a id="sport" href="/sports/tennis">Tennis</a>`;
  document.addEventListener("click", stay);
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
  await show(null);
});
afterEach(async () => {
  await act(async () => root.unmount());
  await wait(10_000);
  await act(async () => { await mutate(() => true, undefined, { revalidate: false }); });
  document.removeEventListener("click", stay);
  jest.useRealTimers();
  global.fetch = realFetch;
});

const tap = (id: string, init: MouseEventInit = {}) =>
  act(async () => { document.getElementById(id)!.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, ...init })); });
const rest = (id: string, pointerType = "mouse") => act(async () => {
  const over = new MouseEvent("pointerover", { bubbles: true });
  Object.defineProperty(over, "pointerType", { value: pointerType });
  document.getElementById(id)!.dispatchEvent(over);
});

test("the market is read during the page's own load, once, so its number is there when the page is", async () => {
  await tap("market");
  await wait(ROUTE_MS);
  await show(61);
  expect(host.textContent).toBe("Market 61, read 1");
  await wait(1000);
  expect(reads()).toHaveLength(1);

  // The same page opened without a tap, from an address: the wait it had before.
  await show(62);
  expect(host.textContent).toBe("Loading");
  await wait(ANSWER_MS);
  expect(host.textContent).toBe("Market 62, read 2");
});

test("a slow answer is joined, not asked for again", async () => {
  await tap("market");
  await wait(100);
  await show(61);
  expect(host.textContent).toBe("Loading");
  await wait(ANSWER_MS - 100);
  expect(host.textContent).toBe("Market 61, read 1");
  expect(reads()).toHaveLength(1);
});

test("a market seen before opens with its last number, and is read again", async () => {
  await tap("market");
  await wait(ROUTE_MS);
  await wait(60_000);
  await show(61);
  expect(host.textContent).toBe("Market 61, read 1");
  await wait(ANSWER_MS + 20); // drawn first, then asked for on the next frame
  expect(host.textContent).toBe("Market 61, read 2");
});

describe("a read ahead that failed is forgotten", () => {
  const restAndRead = async (id: string) => {
    await rest(id);
    await wait(121); // the mouse has rested long enough: the read starts
    await wait(ANSWER_MS);
  };

  test("the page that opens 15 seconds later asks for itself", async () => {
    refusals = 1;
    await restAndRead("market");
    await wait(15_000);
    await tap("market");
    await wait(ROUTE_MS);
    await show(61);
    await wait(ANSWER_MS);
    expect(host.textContent).toBe("Market 61, read 2");
    expect(reads()).toHaveLength(2);
  });

  test("also when it is opened from the keyboard or an address, without a tap", async () => {
    refusals = 1;
    await restAndRead("market");
    await wait(15_000);
    await show(61);
    await wait(ANSWER_MS);
    expect(host.textContent).toBe("Market 61, read 2");
  });

  test("and a mouse that rests on it again reads it again", async () => {
    refusals = 1;
    await restAndRead("market");
    await rest("sport");
    await restAndRead("market");
    expect(reads()).toHaveLength(2);
    await rest("sport");
    await restAndRead("market"); // it is there now: nothing more to ask
    expect(reads()).toHaveLength(2);
    await show(61);
    expect(host.textContent).toBe("Market 61, read 2");
  });

  test("a page that waits for the read ahead says so when it fails, and can ask again", async () => {
    refusals = 1;
    await tap("market");
    await wait(100);
    await show(61);
    await wait(ANSWER_MS);
    expect(host.textContent).toBe("Retry");
    await act(async () => { void mutate(["futures-market", 61, VERIFIED_TITLE]); });
    await wait(ANSWER_MS);
    expect(host.textContent).toBe("Market 61, read 2");
  });
});

test("only the way to a market page costs a read", async () => {
  await tap("market", { metaKey: true });
  await tap("market", { ctrlKey: true });
  await tap("pin");
  await tap("tab");
  await tap("sport");
  await rest("market", "touch");
  await wait(1000);
  expect(asked).toEqual([]);

  await tap("game");
  expect(asked).toHaveLength(3);
  expect(asked.every((url) => url.includes("/api/events/71"))).toBe(true);
});

test("a mouse has to rest on the card, and a wandering one stops after eight", async () => {
  await rest("market");
  await wait(100);
  await rest("sport");
  await wait(1000);
  expect(reads()).toHaveLength(0);

  for (let n = 100; n < 112; n += 1) {
    document.getElementById("other")!.setAttribute("href", `/futures/${n}`);
    await rest("other");
    await wait(121);
    await rest("sport");
  }
  expect(reads()).toHaveLength(8);
});

test("the market page reads by the key used here", () => {
  const page = fs.readFileSync(path.join(process.cwd(), "app/futures/[id]/page.tsx"), "utf8");
  expect(page).toContain('isValidId ? ["futures-market", marketId, VERIFIED_TITLE] : null,');
  expect(page).toContain("() => fetchFuturesMarket(marketId, { representation: VERIFIED_TITLE }),");
});
