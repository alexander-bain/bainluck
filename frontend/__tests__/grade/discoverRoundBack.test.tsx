/** @jest-environment jsdom */

/**
 * Back in the Discover round: look at an earlier card again, see what you chose, and
 * change it. The server below keeps one grade for each card, as the real one does, so
 * a test can count what is stored after every change. Every card is made up.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import DiscoverRound from "@/components/admin/DiscoverRound";
import { adminFetch } from "@/lib/adminFetch";

const mockSession = { mode: "account", accessLevel: "owner", secret: "made-up" };
jest.mock("@/components/admin/AdminAuthProvider", () => ({ useAdminAuth: () => mockSession }));
jest.mock("@/lib/adminFetch", () => ({ adminFetch: jest.fn() }));

const ROUND = "/api/admin/ranking-judgments/discover-round";
const names = ["Inlet City opens the harbor by spring", "A second ferry comes to Port Lark", "Moonberry wins best short film"];
const cards = names.map((name, i) => ({
  name, market_id: i + 1, id: i + 1, card_fingerprint: `stamp-${i + 1}`, selection_reason: "random", rank: i + 30,
  type: "futures", item_type: "futures", category: "News", source: "Archive", hook_description: null, image_url: null,
  rendered_probability: 0.62, top_outcomes: [{ name: "Yes", probability: 0.62, rendered_percent: 62 }, { name: "No", probability: 0.38, rendered_percent: 38 }],
}));
const choices = ["Great", "Keep", "Fix", "Dull", "Drop"].map((label) => ({ label, value: label.toLowerCase(), hint: "A hint" }));

/** What the server has stored, by the id of the grade. */
let stored: Map<number, { market_id: number; label: string }>;
let changed: Set<number>;
/** The server will not take a grade back, as when it does not know who is asking. */
let refuses: boolean;
let sent: string[];
/** What happens to the next request of this method: lost before the server sees it, or only its reply is. */
let trouble: Partial<Record<string, "lost" | "reply lost">>;
let hold: (() => void) | null;
let host: HTMLElement;
let root: Root;
let skips: { current: Set<number> };
let nextId: number;

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, json: async () => body }) as Response;
const counts = () => ({ total: 12 + stored.size, held_back: 3 });
const labels = () => [...stored.values()].sort((a, b) => a.market_id - b.market_id).map(({ market_id, label }) => `${market_id} ${label}`);

function server(path: string, init: RequestInit = {}): Response {
  if (init.method === "DELETE") {
    const id = Number(path.split("/").pop());
    // It never says whether a grade that is not yours is there at all.
    if (refuses || !stored.delete(id)) return reply({ detail: "not yours to remove" }, 403);
    return reply({ status: "deleted", id });
  }
  if (init.method !== "POST") {
    return reply({ choices, items: cards.filter((c) => ![...stored.values()].some((g) => g.market_id === c.market_id)), ...counts() });
  }
  const body = JSON.parse(String(init.body));
  if (changed.has(body.market_id) || [...stored.values()].some((g) => g.market_id === body.market_id)) return reply({ detail: "no" }, 409);
  const id = nextId++;
  stored.set(id, body);
  return reply({ status: "ok", id, label: body.label, ...counts() });
}

const text = () => host.querySelector("dialog")?.textContent ?? "";
const buttons = () => Array.from(host.querySelectorAll<HTMLButtonElement>("dialog button"));
const button = (words: string) => {
  const found = buttons().find((b) => b.firstChild?.textContent === words);
  if (!found) throw new Error(`No button says ${words}`);
  return found;
};
const press = (words: string) => act(async () => button(words).click());
const chosen = () => buttons().filter((b) => b.getAttribute("aria-pressed") === "true").map((b) => b.firstChild?.textContent);
const line = () => host.querySelector('[data-testid="discover-earlier-grade"]')?.textContent ?? null;

beforeAll(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () { this.open = false; };
});
beforeEach(async () => {
  stored = new Map();
  changed = new Set();
  refuses = false;
  sent = [];
  trouble = {};
  hold = null;
  nextId = 41;
  skips = { current: new Set() };
  jest.mocked(adminFetch).mockReset().mockImplementation(async (path, _secret, init = {}) => {
    const method = init.method ?? "GET";
    if (method !== "GET") sent.push(method === "DELETE" ? `DELETE ${path.split("/").pop()}` : `POST ${JSON.parse(String(init.body)).label}`);
    expect(method === "DELETE" ? path : ROUND).toBe(path);
    const plan = trouble[method];
    delete trouble[method];
    if (plan === "lost") throw new TypeError("Failed to fetch");
    const answer = server(path, init);
    if (plan === "reply lost") throw new TypeError("Failed to fetch");
    if (hold) await new Promise<void>((go) => { hold = go; });
    return answer;
  });
  host = document.body.appendChild(document.createElement("main"));
  root = createRoot(host);
  await act(async () => root.render(<DiscoverRound close={() => {}} skips={skips} />));
  await press("Start round");
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

test("goes back one card, shows what was chosen, and changes it without counting it twice", async () => {
  expect(button("← Back").disabled).toBe(true);
  await press("Keep");
  expect(text()).toContain("2 of 3");
  await press("← Back");
  expect(text()).toContain(names[0]);
  expect(text()).toContain("1 of 3");
  expect(line()).toBe("You chose Keep. Tap another to change it.");
  expect(chosen()).toEqual(["Keep"]);
  // Looking sends nothing.
  expect(sent).toEqual(["POST keep"]);

  await press("Great");
  expect(sent).toEqual(["POST keep", "DELETE 41", "POST great"]);
  expect(labels()).toEqual(["1 great"]);
  expect(text()).toContain("Grade changed.");
  expect(text()).toContain("2 of 3");
  expect(line()).toBeNull();
  await press("Finish now");
  expect(text()).toContain("Answered this round1");
  expect(text()).toContain("Discover judgments stored13");
});

test("the same grade again, or Next, sends nothing", async () => {
  await press("Keep");
  await press("← Back");
  await press("Keep");
  expect(text()).toContain("2 of 3");
  await press("← Back");
  await press("Next →");
  expect(text()).toContain("2 of 3");
  expect(chosen()).toEqual([]);
  expect(sent).toEqual(["POST keep"]);
  expect(labels()).toEqual(["1 keep"]);
});

test("goes back as many cards as wanted, and forward again to where the round was", async () => {
  await press("Keep");
  await press("Dull");
  await press("← Back");
  await press("← Back");
  expect(button("← Back").disabled).toBe(true);
  await press("Drop");
  // On to the next card, which has a grade of its own.
  expect(line()).toBe("You chose Dull. Tap another to change it.");
  await press("Fix");
  expect(text()).toContain("3 of 3");
  expect(line()).toBeNull();
  await press("Great");
  expect(text()).toContain("Round complete");
  expect(labels()).toEqual(["1 drop", "2 fix", "3 great"]);
  expect(text()).toContain("Answered this round3");
  expect(text()).toContain("Discover judgments stored15");
});

test("a skipped card can be graded after all, and is then no longer skipped", async () => {
  await press("Skip");
  expect(skips.current).toEqual(new Set([1]));
  await press("← Back");
  expect(line()).toBe("This card has no grade yet.");
  expect(buttons().some((b) => b.textContent === "Skip")).toBe(false);
  await press("Keep");
  expect(sent).toEqual(["POST keep"]);
  expect(text()).toContain("Grade saved.");
  expect(skips.current).toEqual(new Set());
  await press("Finish now");
  expect(text()).toContain("Answered this round1");
  expect(text()).toContain("Skipped this round0");
});

test("the last card can be changed from the end of the round, and after Finish now", async () => {
  for (const label of ["Keep", "Keep", "Keep"]) await press(label);
  expect(text()).toContain("Round complete");
  await press("Back to last card");
  expect(text()).toContain("3 of 3");
  await press("Drop");
  expect(text()).toContain("Round complete");
  expect(labels()).toEqual(["1 keep", "2 keep", "3 drop"]);

  await press("Back to last card");
  await press("← Back");
  await press("← Back");
  await press("Finish now");
  await press("Back to last card");
  expect(text()).toContain("3 of 3");
  expect(line()).toBe("You chose Drop. Tap another to change it.");
});

test.each([["lost", ["1 keep"]], ["reply lost", []]] as const)(
  "when taking the old grade back is %s, it does not say the old one still stands, and trying again settles it", async (how, left) => {
    await press("Keep");
    await press("← Back");
    trouble.DELETE = how;
    await press("Great");
    expect(labels()).toEqual(left);
    expect(text()).toContain("Could not confirm that change. Choose again.");
    expect(line()).toBe("We could not confirm the grade on this card. Choose again.");
    expect(chosen()).toEqual([]);
    expect(text()).toContain("1 of 3");
    // Still true after moving away and coming back.
    await press("Next →");
    await press("← Back");
    expect(line()).toBe("We could not confirm the grade on this card. Choose again.");
    // Even the grade it had before is sent again, because it may be gone.
    await press("Keep");
    expect(sent).toEqual(["POST keep", "DELETE 41", "DELETE 41", "POST keep"]);
    expect(labels()).toEqual(["1 keep"]);
    expect(text()).toContain("2 of 3");
  },
);

test("when saving the new grade is lost on the way, choosing again saves one", async () => {
  await press("Keep");
  await press("← Back");
  trouble.POST = "lost";
  await press("Great");
  expect(labels()).toEqual([]);
  expect(line()).toBe("We could not confirm the grade on this card. Choose again.");
  await press("Finish now");
  expect(text()).toContain("Answered this round0");
  expect(text()).toContain("Skipped this round0");
  expect(text()).toContain("Not confirmed1");
  await press("Back to last card");
  await press("Great");
  expect(labels()).toEqual(["1 great"]);
  expect(sent).toEqual(["POST keep", "DELETE 41", "POST great", "POST great"]);
});

test("when only the reply to the new grade is lost, a second try never makes two", async () => {
  await press("Keep");
  await press("← Back");
  trouble.POST = "reply lost";
  await press("Great");
  expect(line()).toBe("We could not confirm the grade on this card. Choose again.");
  await press("Great");
  expect(labels()).toEqual(["1 great"]);
  expect(text()).toContain("No new answer saved.");
  expect(chosen()).toEqual([]);
  await press("Next →");
  expect(text()).toContain("2 of 3");
});

test("a card that changed in between says the earlier grade was taken back", async () => {
  await press("Keep");
  await press("← Back");
  changed.add(1);
  await press("Great");
  expect(labels()).toEqual([]);
  expect(text()).toContain("Your earlier grade was taken back.");
  expect(text()).toContain("No new answer saved.");
  expect(line()).toBe("This card has no grade yet.");
  expect(buttons().some((b) => b.textContent?.startsWith("Great"))).toBe(false);
  await press("Next →");
  expect(text()).toContain("2 of 3");
});

test("when the server will not take the old grade back, it never says that it did", async () => {
  await press("Keep");
  await press("← Back");
  refuses = true;
  await press("Great");
  expect(labels()).toEqual(["1 keep"]);
  expect(text()).not.toContain("taken back");
  expect(text()).not.toContain("Grade changed.");
  expect(text()).toContain("No new answer saved.");
  expect(line()).toBe("We could not confirm the grade on this card. Choose again.");
});

test("while a change is on its way nothing else can be tapped, so it is sent once", async () => {
  await press("Keep");
  await press("← Back");
  hold = () => {};
  await press("Great");
  expect(buttons().every((b) => b.disabled)).toBe(true);
  await press("Great");
  await press("← Back");
  await press("Next →");
  expect(sent).toEqual(["POST keep", "DELETE 41"]);
  const go = hold as () => void;
  hold = null;
  await act(async () => go());
  expect(sent).toEqual(["POST keep", "DELETE 41", "POST great"]);
  expect(labels()).toEqual(["1 great"]);
});

test("a fresh round starts at its first card with nothing to go back to", async () => {
  await press("Keep");
  await press("← Back");
  await press("Finish now");
  await press("Start a fresh round");
  expect(text()).toContain("1 of 2");
  expect(button("← Back").disabled).toBe(true);
  expect(line()).toBeNull();
});
