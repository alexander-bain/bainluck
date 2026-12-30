/** @jest-environment jsdom */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import CardReveal, { type RevealSlot } from "@/app/guess/CardReveal";
import StartPage from "@/app/guess/start/StartPageClient";
import { fullGuess } from "@/lib/guess/engine";
import type { PackCard } from "@/lib/guess/types";
import { _resetFunnelQueueForTest, flushFunnelCounts, recordFunnelStep } from "@/lib/funnelCount";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(), useScrollDepth: jest.fn(), useEngagementTime: jest.fn(),
}));
jest.mock("@/components/AuthProvider", () => ({ useOptionalAuthContext: () => null }));

let root: Root;
let host: HTMLDivElement;
const post = jest.fn();
const realFetch = global.fetch;

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  window.localStorage.clear();
  window.sessionStorage.clear();
  _resetFunnelQueueForTest();
  post.mockReset().mockResolvedValue({ ok: true, status: 202, json: async () => ({ accepted: 1 }) });
  global.fetch = post as unknown as typeof fetch;
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  global.fetch = realFetch;
});

test.each([
  ["/guess/start?c=m07", "m07"],
  ["/guess/start?utm_source=social&utm_campaign=m12", "m12"],
  ["/guess/start?c=somebody-made-this-up", "none"],
  ["/guess/start", "none"],
])("whoever comes by %s is counted in the game under %s", async (address, campaign) => {
  window.history.replaceState({}, "", address);
  await act(async () => root.render(<StartPage />));
  const play = host.querySelector<HTMLAnchorElement>('[data-testid="start-today"]');
  expect(play?.getAttribute("href")).toBe("/guess?from=start");

  // The game opens at the button's own address and counts the arrival there.
  window.history.replaceState({}, "", play!.getAttribute("href")!);
  recordFunnelStep("G", "arrived");
  await flushFunnelCounts();
  const counted = JSON.parse(String(post.mock.calls.at(-1)?.[1]?.body));
  expect(counted).toMatchObject({ step: "arrived", door: "G", campaign });
});

/** What a screen reader says: hidden parts are left out, a picture is its description. */
function spoken(el: Element): string {
  const copy = el.cloneNode(true) as Element;
  copy.querySelectorAll('[aria-hidden="true"]').forEach((node) => node.remove());
  copy.querySelectorAll("img").forEach((img) => img.replaceWith(img.getAttribute("alt") ?? ""));
  const parts: string[] = [];
  const walker = document.createTreeWalker(copy, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) parts.push(walker.currentNode.textContent ?? "");
  return parts.map((part) => part.trim()).filter(Boolean).join(" ");
}

const base = { topic: "Odd stuff", emoji: "🎯", short: "A pie contest", context: "", prompt: "A pie contest is held" };
const TAP_CARDS = {
  side: { ...base, id: "a", kind: "side", answer: 64 },
  versus: {
    ...base, id: "b", kind: "versus",
    options: [{ label: "Otterfield", percent: 61 }, { label: "Larkmere", percent: 39 }],
  },
  four: { ...base, id: "c", kind: "four", answer: 35, options: [10, 35, 60, 85] },
  leader: {
    ...base, id: "d", kind: "leader",
    options: [
      { label: "Tidewater", percent: 41 }, { label: "Copperline", percent: 22 },
      { label: "Marigold", percent: 9 }, { label: "Saltmarsh", percent: 5 },
    ],
  },
} as unknown as Record<string, PackCard>;

test.each(Object.keys(TAP_CARDS))("a %s answer tells a listener who picked which choice, and which was right", async (kind) => {
  const card = TAP_CARDS[kind];
  const right = fullGuess(card);
  const wrong = right === 0 ? 1 : 0;
  const slot = (name: string, guess: number, house = false): RevealSlot => ({
    name, guess, points: guess === right ? 10 : 0, dot: "bg-accent-brand", house,
    pureLuckPose: house ? "wrong" : undefined,
  });
  await act(async () => root.render(
    <CardReveal card={card} slots={[slot("You", right), slot("Mina Brook", wrong), slot("Pure Luck", wrong, true)]} />,
  ));
  const rows = [...host.querySelectorAll('[data-testid="choices"] > li')];
  const rightRow = spoken(rows.find((row) => row.getAttribute("data-right") === "yes")!);
  expect(rightRow).toMatch(/\bright\b/);
  expect(rightRow).toMatch(/\bYou$/);

  const others = rows.filter((row) => row.getAttribute("data-right") !== "yes").map(spoken);
  expect(others.filter((words) => /Mina Brook/.test(words) && /Pure Luck/.test(words))).toHaveLength(1);
  expect(others.join(" ")).not.toMatch(/\bYou\b/);
});
