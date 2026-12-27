/** @jest-environment jsdom */

/**
 * Back in the Discover round: look at an earlier card again, see what you chose, and
 * change it. The server below keeps one grade for each card and changes it in place, as
 * the real one does, so a test can look at what is stored after every tap. Every card is
 * made up.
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
/** Cards that look different now, so a first grade for one is refused. */
let changed: Set<number>;
let sent: string[];
/** What happens to the next save: lost before the server sees it, or only its reply is. */
let trouble: "lost" | "reply lost" | null;
let hold: (() => void) | null;
let host: HTMLElement;
let root: Root;
let skips: { current: Set<number> };
let nextId: number;

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, json: async () => body }) as Response;
const counts = () => ({ total: 12 + stored.size, held_back: 3 });
const labels = () => [...stored.values()].sort((a, b) => a.market_id - b.market_id).map(({ market_id, label }) => `${market_id} ${label}`);

function server(init: RequestInit = {}): Response {
  if (init.method !== "POST") {
    return reply({ choices, items: cards.filter((c) => ![...stored.values()].some((g) => g.market_id === c.market_id)), ...counts() });
  }
  const { market_id, label, revise } = JSON.parse(String(init.body));
  const own = [...stored].find(([, grade]) => grade.market_id === market_id);
  if (own && revise) own[1].label = label;
  else if (own || changed.has(market_id)) return reply({ detail: "no" }, 409);
  const id = own?.[0] ?? nextId++;
  stored.set(id, { market_id, label });
  return reply({ status: "ok", id, label, ...counts() });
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
  sent = [];
  trouble = null;
  hold = null;
  nextId = 41;
  skips = { current: new Set() };
  jest.mocked(adminFetch).mockReset().mockImplementation(async (path, _secret, init = {}) => {
    expect(path).toBe(ROUND);
    const save = init.method === "POST";
    if (save) {
      const { market_id, label, revise } = JSON.parse(String(init.body));
      sent.push(`${revise ? "change" : "save"} ${market_id} ${label}`);
    } else expect(init.method).toBeUndefined();
    const plan = save ? trouble : null;
    if (save) trouble = null;
    if (plan === "lost") throw new TypeError("Failed to fetch");
    const answer = server(init);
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

const DOUBT = "Could not confirm your grade on this card. Choose again.";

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
  expect(sent).toEqual(["save 1 keep"]);

  await press("Great");
  expect(sent).toEqual(["save 1 keep", "change 1 great"]);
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
  expect(sent).toEqual(["save 1 keep"]);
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
  expect(sent).toEqual(["save 1 keep"]);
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

test.each([["lost", "1 keep"], ["reply lost", "1 great"]] as const)(
  "when a change is %s, one grade is stored, it does not say which, and choosing again settles it", async (how, left) => {
    await press("Keep");
    await press("← Back");
    trouble = how;
    await press("Great");
    // Closed now, the page would leave exactly one grade behind: the old one or the new one.
    expect(labels()).toEqual([left]);
    expect(line()).toBe(DOUBT);
    expect(chosen()).toEqual([]);
    expect(text()).toContain("1 of 3");
    // Still true after moving away and coming back.
    await press("Next →");
    expect(line()).toBeNull();
    await press("← Back");
    expect(line()).toBe(DOUBT);
    await press("Finish now");
    expect(text()).toContain("Answered this round0");
    expect(text()).toContain("Skipped this round0");
    expect(text()).toContain("Not confirmed1");
    expect(text()).toContain("Discover judgments storedAt least 13");
    await press("Back to last card");
    // Even the grade it had before is sent again, because it may not be the one stored.
    await press("Keep");
    expect(sent).toEqual(["save 1 keep", "change 1 great", "change 1 keep"]);
    expect(labels()).toEqual(["1 keep"]);
    expect(text()).toContain("Grade saved.");
    await press("Finish now");
    expect(text()).toContain("Answered this round1");
    expect(text()).not.toContain("Not confirmed");
    expect(text()).toContain("Discover judgments stored13");
  },
);

test.each(["lost", "reply lost"] as const)(
  "closed in the middle of a change that is %s, and opened again, the card is still graded once", async (how) => {
    await press("Keep");
    await press("← Back");
    trouble = how;
    await press("Great");
    await act(async () => root.unmount());
    expect(stored.size).toBe(1);
    root = createRoot(host);
    await act(async () => root.render(<DiscoverRound close={() => {}} skips={skips} />));
    await press("Start round");
    // The graded card is not dealt again, and nothing is left over from before.
    expect(text()).toContain("1 of 2");
    expect(text()).toContain(names[1]);
    await press("Keep");
    await press("Finish now");
    expect(text()).toContain("Discover judgments stored14");
    expect(text()).not.toContain("Not confirmed");
  },
);

test.each([["lost", []], ["reply lost", ["2 dull"]]] as const)(
  "when a first save is %s, Skip and Back do not call the card empty", async (how, left) => {
    await press("Keep");
    trouble = how;
    await press("Dull");
    expect(text()).toContain("2 of 3");
    expect(line()).toBe(DOUBT);
    await press("Skip");
    expect(text()).toContain("3 of 3");
    await press("← Back");
    expect(line()).toBe(DOUBT);
    expect(labels()).toEqual(["1 keep", ...left]);
    await press("Finish now");
    expect(text()).toContain("Answered this round1");
    expect(text()).toContain("Skipped this round0");
    expect(text()).toContain("Not confirmed1");
    expect(text()).toContain("Discover judgments storedAt least 13");
    expect(text()).toContain("Held back for testingAt least 3");
    // One more tap settles it, with one grade on the card whichever way it went.
    await press("Back to last card");
    await press("Fix");
    expect(sent.slice(1)).toEqual(["save 2 dull", "change 2 fix"]);
    expect(labels()).toEqual(["1 keep", "2 fix"]);
    expect(skips.current).toEqual(new Set());
    await press("Finish now");
    expect(text()).toContain("Answered this round2");
    expect(text()).toContain("Discover judgments stored14");
  },
);

test("a first save that got no reply can be tried again right there, and is stored once", async () => {
  trouble = "reply lost";
  await press("Keep");
  expect(text()).toContain("1 of 3");
  await press("Keep");
  expect(labels()).toEqual(["1 keep"]);
  expect(text()).toContain("2 of 3");
  expect(line()).toBeNull();
});

test("a card that changed after it was graded can still be changed, because the grade is on what was shown", async () => {
  await press("Keep");
  await press("← Back");
  changed.add(1);
  await press("Great");
  expect(labels()).toEqual(["1 great"]);
  expect(text()).toContain("Grade changed.");
});

test("a refusal is certain: the card has no grade, and it never says to choose with nothing to choose from", async () => {
  // The save never arrived, and by the second try the card had changed.
  trouble = "lost";
  await press("Keep");
  changed.add(1);
  await press("Keep");
  const refusal = () => {
    expect(text()).toContain("No new answer saved.");
    expect(text()).not.toContain("Choose again");
    expect(line()).toBeNull();
    expect(buttons().some((b) => b.textContent?.startsWith("Great"))).toBe(false);
  };
  refusal();
  await press("Skip");
  await press("← Back");
  refusal();
  await press("Next →");
  expect(text()).toContain("2 of 3");
  await press("Finish now");
  expect(text()).toContain("Skipped this round1");
  expect(text()).not.toContain("Not confirmed");
  expect(text()).toContain("Discover judgments stored12");
});

test("when an earlier grade is gone from the server and the card has changed, the page stops showing it", async () => {
  await press("Keep");
  await press("← Back");
  stored.clear();
  changed.add(1);
  await press("Great");
  expect(text()).toContain("No new answer saved.");
  expect(chosen()).toEqual([]);
  await press("Finish now");
  expect(text()).toContain("Answered this round0");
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
  expect(sent).toEqual(["save 1 keep", "change 1 great"]);
  const go = hold as () => void;
  hold = null;
  await act(async () => go());
  expect(sent).toEqual(["save 1 keep", "change 1 great"]);
  expect(labels()).toEqual(["1 great"]);
});

test("a fresh round starts at its first card with nothing to go back to", async () => {
  trouble = "reply lost";
  await press("Keep");
  await press("Dull");
  await press("← Back");
  trouble = "reply lost";
  await press("Fix");
  await press("Finish now");
  await press("Start a fresh round");
  expect(text()).toContain("1 of 2");
  expect(button("← Back").disabled).toBe(true);
  expect(line()).toBeNull();
  await press("Keep");
  await press("Finish now");
  expect(text()).not.toContain("Not confirmed");
});
