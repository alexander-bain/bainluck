/** @jest-environment jsdom */
/** What people picked, in three views: Alex, friends and family, everyone (#16556, 3A). */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  useAdminAuth: () => ({ secret: "account-token" }),
}));

import PickResults from "@/components/admin/PickResults";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const view = (id: string, label: string, pairs: number, more: object = {}) => ({
  id,
  label,
  people: pairs ? 3 : 0,
  pairs,
  pairs_last_7_days: pairs,
  one_was_more_fun: pairs / 2,
  both: pairs / 4,
  neither: pairs / 4,
  guesses: pairs * 2,
  right: pairs,
  arms: pairs ? [{ arm: "exploit", pairs, neither: pairs / 4 }] : [],
  most_fun: [],
  least_fun: [],
  ...more,
});
const line = (market_id: number, title: string, fun: number, shown: number) => ({ market_id, title, fun, shown });

let reply: { status?: number; json: unknown };
let host: HTMLDivElement;
let root: Root;
const text = () => host.textContent ?? "";
const settle = async () => {
  for (let i = 0; i < 4; i += 1) await act(async () => new Promise((r) => setTimeout(r, 0)));
};
const open = async () => {
  await act(async () =>
    root.render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
        <PickResults />
      </SWRConfig>,
    ),
  );
  await settle();
};
const show = async (label: string) => {
  const button = [...host.querySelectorAll("button")].find((b) => b.textContent === label)!;
  await act(async () => button.click());
};

beforeEach(() => {
  reply = {
    json: {
      views: [
        view("alex", "Alex", 0),
        view("friends", "Friends and family", 40, {
          arms: [
            { arm: "exploit", pairs: 36, neither: 9 },
            { arm: "explore_wide_spread", pairs: 4, neither: 1 },
          ],
          most_fun: [line(7, "Snow in Summit City by Friday?", 9, 10)],
          least_fun: [line(8, "Will the harbor ferry run all winter?", 1, 8)],
        }),
        view("everyone", "Everyone", 60),
      ],
      cards: { ready: 214, explorable: 9 },
      private_pairs_left_out: 12,
      cut: false,
    },
  };
  global.fetch = jest.fn(async (input: RequestInfo | URL) => {
    expect(new URL(String(input)).pathname).toBe("/api/admin/taste-arena/results");
    const { status = 200, json } = reply;
    return { ok: status < 400, status, json: async () => json, text: async () => JSON.stringify(json) } as Response;
  }) as typeof fetch;
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

it("opens on friends and family, and the other two views are one press away", async () => {
  await open();
  expect(text()).toContain("40");
  expect(text()).toContain("One was more fun50%Both 25%, neither 25%");
  expect(host.querySelector('a[href="/futures/7"]')?.closest("li")?.textContent).toContain("9 of 10");
  expect(host.querySelector('a[href="/futures/8"]')?.closest("li")?.textContent).toContain("1 of 8");
  // The two arms are kept apart.
  expect(text()).toContain("Regular pairs: 36. Neither card was fun in 25%.");
  expect(text()).toContain("Explore pairs: 4, which is 10% of all pairs.");
  await show("Everyone");
  expect(text()).toContain("60 in the last 7 days");
  expect(text()).toContain("Explore pairs: none yet.");
});

it("says a view is empty in words, and says what is not counted", async () => {
  await open();
  await show("Alex");
  expect(text()).toContain("No public pair has been judged yet.");
  expect(text()).toContain("12 pairs with a private card are left out.");
});

it("says how many cards are left to deal, and never calls an unread count zero", async () => {
  await open();
  expect(text()).toContain("Ready to deal now: 214 cards, enough for 17 new rounds each. 9 of them");
  await act(async () => root.unmount());
  root = createRoot(host);
  (reply.json as { cards: unknown }).cards = null;
  await open();
  expect(text()).toContain("could not be read just now");
  expect(text()).not.toContain("Ready to deal now");
});

it("never shows a failed read as nobody having played", async () => {
  reply = { status: 503, json: { detail: "down" } };
  await open();
  expect(host.querySelector('[role="alert"]')?.textContent).toContain("The picks could not be loaded.");
  expect(text()).not.toContain("No friend has judged a pair yet");
});
