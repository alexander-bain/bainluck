/** @jest-environment jsdom */

/**
 * Back in the Discover round: look at the last card again, see what you chose, and change
 * it. The server below keeps the first grade a card gets and refuses a second, as the real
 * one does. So the page sends a grade only when the owner goes on, finishes or leaves, and
 * a test can look at what is stored after every tap. Every card is made up.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import DiscoverRound from "@/components/admin/DiscoverRound";
import { adminFetch } from "@/lib/adminFetch";

const mockSession = { mode: "account", accessLevel: "owner", secret: "made-up" };
jest.mock("@/components/admin/AdminAuthProvider", () => ({ useAdminAuth: () => mockSession }));
jest.mock("@/lib/adminFetch", () => ({ adminFetch: jest.fn() }));

const ROUND = "/api/admin/ranking-judgments/discover-round";
const allNames = [
  "Inlet City opens the harbor by spring",
  "A second ferry comes to Port Lark",
  "Moonberry wins best short film",
  "Cedar Basin completes trail bridge",
];
const makeCards = (count: number) =>
  allNames.slice(0, count).map((name, i) => ({
    name, market_id: i + 1, id: i + 1, card_fingerprint: `stamp-${i + 1}`, selection_reason: "random", rank: i + 30,
    type: "futures", item_type: "futures", category: "News", source: "Archive", hook_description: null, image_url: null,
    rendered_probability: 0.62, top_outcomes: [{ name: "Yes", probability: 0.62, rendered_percent: 62 }, { name: "No", probability: 0.38, rendered_percent: 38 }],
  }));
const names = allNames.slice(0, 3);
const cards = makeCards(3);
let activeCards = cards;
const choices = ["Great", "Keep", "Fix", "Dull", "Drop"].map((label) => ({ label, value: label.toLowerCase(), hint: "A hint" }));

/** What the server has stored: the current grade of each card (updated in place on revise). */
let stored: Map<number, string>;
/** Earlier answers preserved per card when revised (#16314 / 905 A). */
let earlierAnswers: Map<number, string[]>;
/** Cards that look different now, so a new or refused grade is rejected with 409. */
let changed: Set<number>;
let sent: string[];
let sentMeta: Array<{ market_id: number; label: string; revise: boolean }>;
/** What happens to the next save: lost before the server sees it, or only its reply is. */
let trouble: "lost" | "reply lost" | null;
let hold: (() => void) | null;
let clock = 0;
let host: HTMLElement;
let root: Root;
let skips: { current: Set<number> };
let closed: boolean[];

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, json: async () => body }) as Response;
const counts = () => ({ total: 12 + stored.size, held_back: 3 });
const labels = () => [...stored].sort(([a], [b]) => a - b).map(([card, label]) => `${card} ${label}`);

function server(init: RequestInit = {}): Response {
  if (init.method !== "POST") return reply({ choices, items: activeCards.filter((c) => !stored.has(c.market_id)), ...counts() });
  const { market_id, label, revise } = JSON.parse(String(init.body));
  if (revise && stored.has(market_id)) {
    if (changed.has(market_id)) return reply({ detail: "no" }, 409);
    const prev = stored.get(market_id)!;
    if (prev !== label) {
      earlierAnswers.set(market_id, [...(earlierAnswers.get(market_id) ?? []), prev]);
      stored.set(market_id, label);
    }
    return reply({ status: "ok", id: 40 + market_id, label, ...counts() });
  }
  if (stored.has(market_id) || changed.has(market_id)) return reply({ detail: "no" }, 409);
  stored.set(market_id, label);
  return reply({ status: "ok", id: 40 + market_id, label, ...counts() });
}

const text = () => host.querySelector("dialog")?.textContent ?? "";
const buttons = () => Array.from(host.querySelectorAll<HTMLButtonElement>("dialog button"));
const has = (words: string) => buttons().some((b) => b.firstChild?.textContent === words);
const button = (words: string) => {
  const found = buttons().find((b) => b.firstChild?.textContent === words);
  if (!found) throw new Error(`No button says ${words}`);
  return found;
};
/** One tap, a second after the last one. */
const press = (words: string) => {
  clock += 1000;
  return act(async () => button(words).click());
};
const chosen = () => buttons().filter((b) => b.getAttribute("aria-pressed") === "true").map((b) => b.firstChild?.textContent);
const line = () => host.querySelector('[data-testid="discover-last-grade"]')?.textContent ?? null;
const alert = () => host.querySelector('[role="alert"]')?.textContent ?? null;
const putAway = async (hidden: boolean) => {
  Object.defineProperty(document, "visibilityState", { configurable: true, value: hidden ? "hidden" : "visible" });
  await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
};
const mount = () => act(async () => root.render(<DiscoverRound close={(saved) => closed.push(saved)} skips={skips} />));

beforeAll(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () { this.open = false; };
});
beforeEach(async () => {
  jest.spyOn(Date, "now").mockImplementation(() => clock);
  stored = new Map();
  earlierAnswers = new Map();
  changed = new Set();
  sent = [];
  sentMeta = [];
  closed = [];
  trouble = null;
  hold = null;
  activeCards = cards;
  skips = { current: new Set() };
  jest.mocked(adminFetch).mockReset().mockImplementation(async (path, _secret, init = {}) => {
    expect(path).toBe(ROUND);
    const save = init.method === "POST";
    // Only a save may outlive the page.
    expect(Boolean(init.keepalive)).toBe(save);
    if (save) {
      const { market_id, label, revise = false } = JSON.parse(String(init.body));
      sent.push(`${market_id} ${label}`);
      sentMeta.push({ market_id, label, revise: Boolean(revise) });
    }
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
  await mount();
  await press("Start round");
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  await putAway(false);
  jest.restoreAllMocks();
});

const AGAIN = "Could not confirm your last grade. Try again.";

test("goes back one card, shows what was chosen, and changes it before anything is stored", async () => {
  expect(button("← Back").disabled).toBe(true);
  await press("Keep");
  expect(text()).toContain("2 of 3");
  expect(text()).toContain("You chose Keep. Tap Back to change it.");
  await press("← Back");
  expect(text()).toContain(names[0]);
  expect(text()).toContain("1 of 3");
  expect(line()).toBe("You chose Keep. Tap another to change it.");
  expect(chosen()).toEqual(["Keep"]);
  await press("Great");
  expect(text()).toContain("Changed to Great.");
  expect(text()).toContain("2 of 3");
  expect(line()).toBeNull();
  expect(sent).toEqual([]);

  // The next grade sends it, once, as it was last.
  await press("Dull");
  expect(sent).toEqual(["1 great"]);
  await press("Finish now");
  expect(sent).toEqual(["1 great", "2 dull"]);
  expect(labels()).toEqual(["1 great", "2 dull"]);
  expect(text()).toContain("Answered this round2");
  expect(text()).toContain("Discover judgments stored14");
});

test("the same grade again, or Next, changes nothing", async () => {
  await press("Keep");
  await press("← Back");
  await press("Keep");
  expect(text()).toContain("2 of 3");
  expect(text()).not.toContain("Changed");
  await press("← Back");
  await press("Next →");
  expect(text()).toContain("2 of 3");
  expect(chosen()).toEqual([]);
  expect(sent).toEqual([]);
  await press("Finish now");
  expect(labels()).toEqual(["1 keep"]);
});

test("goes back past the held card to revise an already-saved grade with history intact", async () => {
  await press("Keep");
  await press("Dull");
  await press("← Back");
  expect(text()).toContain("2 of 3");
  expect(button("← Back").disabled).toBe(false);
  await press("← Back");
  expect(text()).toContain("1 of 3");
  expect(line()).toBe("You chose Keep. Tap another to change it.");
  expect(chosen()).toEqual(["Keep"]);
  await press("Great");
  expect(text()).toContain("Changed to Great.");
  expect(sentMeta.at(-1)).toEqual({ market_id: 1, label: "great", revise: true });
  expect(earlierAnswers.get(1)).toEqual(["keep"]);
  expect(labels()).toEqual(["1 great"]);
  // Now on card 2 (held): change it locally and finish.
  await press("Fix");
  await press("Finish now");
  expect(labels()).toEqual(["1 great", "2 fix"]);
  expect(text()).toContain("Answered this round2");
  expect(text()).toContain("Discover judgments stored14");
});

test("a skipped card can be graded after all, and is then no longer skipped", async () => {
  await press("Skip");
  expect(skips.current).toEqual(new Set([1]));
  await press("← Back");
  expect(line()).toBe("You skipped this card.");
  expect(has("Skip")).toBe(false);
  await press("Keep");
  expect(skips.current).toEqual(new Set());
  await press("Finish now");
  expect(labels()).toEqual(["1 keep"]);
  expect(text()).toContain("Answered this round1");
  expect(text()).toContain("Skipped this round0");
});

test("the last card stays with its grade until it is saved, so it can change too", async () => {
  for (const label of ["Keep", "Keep", "Keep"]) await press(label);
  expect(text()).toContain("3 of 3");
  expect(line()).toBe("You chose Keep. Tap another to change it.");
  expect(text()).not.toContain("Tap Back");
  expect(has("Next →")).toBe(false);
  await press("Drop");
  expect(chosen()).toEqual(["Drop"]);
  expect(sent).toEqual(["1 keep", "2 keep"]);
  await press("Save and finish");
  expect(text()).toContain("Round complete");
  expect(labels()).toEqual(["1 keep", "2 keep", "3 drop"]);
  expect(text()).toContain("Answered this round3");
  expect(text()).toContain("Discover judgments stored15");
  expect(has("Back to last card")).toBe(true);
  await press("Back to last card");
  expect(line()).toBe("You chose Drop. Tap another to change it.");
  await press("Great");
  expect(earlierAnswers.get(3)).toEqual(["drop"]);
  expect(labels()).toEqual(["1 keep", "2 keep", "3 great"]);
  expect(sentMeta.at(-1)).toEqual({ market_id: 3, label: "great", revise: true });
  await press("Finish");
  expect(text()).toContain("Round complete");
  expect(text()).toContain("Discover judgments stored15");
});

test("a skip at the end can be graded after all", async () => {
  for (const label of ["Keep", "Keep", "Skip"]) await press(label);
  expect(text()).toContain("Round complete");
  await press("Back to last card");
  expect(line()).toBe("You skipped this card.");
  expect(has("Finish")).toBe(true);
  await press("Great");
  await press("Save and finish");
  expect(labels()).toEqual(["1 keep", "2 keep", "3 great"]);
  expect(text()).toContain("Skipped this round0");
});

test.each(["Dull", "Skip"])("when the last grade gets no reply, %s waits, and the next tap tries again", async (tap) => {
  await press("Keep");
  trouble = "lost";
  await press(tap);
  expect(text()).toContain("2 of 3");
  expect(alert()).toBe(AGAIN);
  expect(skips.current).toEqual(new Set());
  await press(tap);
  expect(alert()).toBeNull();
  expect(text()).toContain("3 of 3");
  expect(sent).toEqual(["1 keep", "1 keep"]);
  expect(labels()).toEqual(["1 keep"]);
});

test("a grade that never arrived can still change, and is sent at once", async () => {
  await press("Keep");
  trouble = "lost";
  await press("Dull");
  await press("← Back");
  expect(line()).toBe("Could not confirm your grade on this card. Choose again.");
  expect(chosen()).toEqual([]);
  await press("Great");
  expect(labels()).toEqual(["1 great"]);
  expect(text()).toContain("2 of 3");
  expect(alert()).toBeNull();
  await press("Finish now");
  expect(text()).toContain("Answered this round1");
  expect(text()).not.toContain("Not confirmed");
});

test.each([["the same grade", "Keep"], ["another grade", "Great"]])(
  "when only the reply was lost, %s uses revise: true and preserves history without duplicating", async (_, choice) => {
    await press("Keep");
    trouble = "reply lost";
    await press("Dull");
    expect(labels()).toEqual(["1 keep"]);
    await press("← Back");
    await press(choice);
    expect(alert()).toBeNull();
    expect(sentMeta.at(-1)?.revise).toBe(true);
    if (choice === "Great") {
      expect(text()).toContain("Changed to Great.");
      expect(labels()).toEqual(["1 great"]);
      expect(earlierAnswers.get(1)).toEqual(["keep"]);
    } else {
      expect(labels()).toEqual(["1 keep"]);
      expect(earlierAnswers.get(1)).toBeUndefined();
    }
    await press("Finish now");
    expect(sent).toHaveLength(2);
    expect(text()).toContain("Answered this round1");
    expect(text()).toContain("Discover judgments stored13");
  },
);

test("without a connection at the end it says so, and the last card can be tried again from there", async () => {
  await press("Keep");
  trouble = "lost";
  await press("Finish now");
  expect(text()).toContain("Round complete");
  expect(alert()).toBe(AGAIN);
  expect(text()).toContain("Not confirmed1");
  await press("Back to last card");
  await press("Keep");
  expect(labels()).toEqual(["1 keep"]);
  await press("Finish now");
  expect(text()).toContain("Answered this round1");
  expect(text()).not.toContain("Not confirmed");
  expect(text()).toContain("Discover judgments stored13");
});

test("a refused grade is not an answer and not a skip", async () => {
  await press("Keep");
  changed.add(1);
  await press("Dull");
  expect(alert()).toBe("Your last grade was not saved. The card changed or is unavailable, or you already reviewed this story.");
  expect(text()).toContain("3 of 3");
  await press("Finish now");
  expect(labels()).toEqual(["2 dull"]);
  expect(text()).toContain("Answered this round1");
  expect(text()).toContain("Skipped this round0");
  expect(text()).toContain("Not saved1");
});

test("when the page is put away the last grade goes out, once, and then it cannot change", async () => {
  await press("Keep");
  await putAway(false);
  expect(sent).toEqual([]);
  await putAway(true);
  expect(labels()).toEqual(["1 keep"]);
  await putAway(false);
  await putAway(true);
  await press("← Back");
  expect(line()).toBe("You chose Keep. Tap another to change it.");
  expect(has("Great")).toBe(true);
  await press("Great");
  expect(sentMeta.at(-1)).toEqual({ market_id: 1, label: "great", revise: true });
  expect(earlierAnswers.get(1)).toEqual(["keep"]);
  expect(labels()).toEqual(["1 great"]);
  await press("Dull");
  expect(sent).toEqual(["1 keep", "1 great"]);
  await press("Finish now");
  expect(labels()).toEqual(["1 great", "2 dull"]);
});

test("revising a saved card that returns 409 leaves the old saved grade intact", async () => {
  await press("Keep");
  await press("Dull");
  changed.add(1);
  await press("← Back");
  await press("← Back");
  expect(line()).toBe("You chose Keep. Tap another to change it.");
  await press("Great");
  expect(alert()).toContain("No new answer saved.");
  expect(labels()).toEqual(["1 keep"]);
  expect(earlierAnswers.get(1)).toBeUndefined();
});

test("hiding right after the first save reply resolves and before the next render sends both choices once in order", async () => {
  // Exact #16314 timing gap repro (comment 8112293893 / 8112586473).
  await press("Keep");
  hold = () => {};
  await press("Dull");
  expect(sent).toEqual(["1 keep"]);
  const go = hold as () => void;
  hold = null;
  await act(async () => {
    go();
    for (let i = 0; i < 30; i += 1) await Promise.resolve();
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "hidden" });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  expect(alert()).toBeNull();
  expect(sent).toEqual(["1 keep", "2 dull"]);
  expect(labels()).toEqual(["1 keep", "2 dull"]);
  expect(earlierAnswers.size).toBe(0);
  // Returning and hiding again sends zero duplicates.
  await putAway(false);
  await putAway(true);
  expect(sent).toEqual(["1 keep", "2 dull"]);
  // And the saved card can still be revised with history preserved.
  await putAway(false);
  await press("← Back");
  await press("Great");
  expect(labels()).toEqual(["1 keep", "2 great"]);
  expect(earlierAnswers.get(2)).toEqual(["dull"]);
});

test("a round that is closed from outside still sends the last grade, and never a second time", async () => {
  await press("Keep");
  await act(async () => root.unmount());
  expect(labels()).toEqual(["1 keep"]);
  root = createRoot(host);
  await mount();
  await press("Start round");
  expect(text()).toContain("1 of 2");
  await press("Keep");
  await press("Finish now");
  await act(async () => root.unmount());
  root = createRoot(host);
  expect(sent).toEqual(["1 keep", "2 keep"]);
});

test("while a grade is on its way nothing else can be tapped, and it is sent once", async () => {
  await press("Keep");
  hold = () => {};
  await press("Dull");
  expect(buttons().every((b) => b.disabled)).toBe(true);
  for (const words of ["Dull", "← Back", "Finish now"]) await press(words);
  await putAway(true);
  await act(async () => root.unmount());
  expect(sent).toEqual(["1 keep"]);
  const go = hold as () => void;
  hold = null;
  await act(async () => go());
  expect(sent).toEqual(["1 keep", "2 dull"]);
  root = createRoot(host);
});

test("the second tap of a double tap does not grade the next card", async () => {
  await press("Keep");
  clock += 150;
  await act(async () => button("Keep").click());
  await act(async () => button("Skip").click());
  expect(text()).toContain("2 of 3");
  expect(sent).toEqual([]);
  await press("← Back");
  await press("Great");
  clock += 150;
  await act(async () => button("Great").click());
  expect(text()).toContain("2 of 3");
  await press("Finish now");
  expect(labels()).toEqual(["1 great"]);
});

test("a fresh round starts at its first card with nothing to go back to", async () => {
  await press("Keep");
  trouble = "reply lost";
  await press("Finish now");
  await press("Start a fresh round");
  expect(text()).toContain("1 of 2");
  expect(button("← Back").disabled).toBe(true);
  await press("Keep");
  await press("Finish now");
  expect(text()).not.toContain("Not confirmed");
});

test("the inbox hears whether a grade was saved", async () => {
  await press("Skip");
  await press("Finish now");
  await press("Back to inbox");
  await press("Start a fresh round");
  await press("Keep");
  await press("Finish now");
  await press("Start a fresh round");
  await press("Back to inbox");
  expect(closed).toEqual([false, true]);
});

test("hiding the page while the first save is in flight sends the second choice once when it lands", async () => {
  await press("Keep");
  hold = () => {};
  await press("Dull");
  expect(sent).toEqual(["1 keep"]);
  await putAway(true);
  const go = hold as () => void;
  hold = null;
  await act(async () => go());
  expect(sent).toEqual(["1 keep", "2 dull"]);
  expect(labels()).toEqual(["1 keep", "2 dull"]);
  expect(text()).toContain("3 of 3");
  await putAway(false);
  await putAway(true);
  expect(sent).toEqual(["1 keep", "2 dull"]);
  await press("← Back");
  expect(line()).toBe("You chose Dull. Tap another to change it.");
  expect(has("Great")).toBe(true);
});

test("hiding the page while the first save is in flight preserves uncertainty if the second reply is lost", async () => {
  await press("Keep");
  hold = () => {};
  await press("Dull");
  await putAway(true);
  trouble = "lost";
  const go = hold as () => void;
  hold = null;
  await act(async () => go());
  expect(sent).toEqual(["1 keep", "2 dull"]);
  expect(labels()).toEqual(["1 keep"]);
  expect(alert()).toBe(AGAIN);
  await putAway(false);
  await press("← Back");
  expect(line()).toBe("Could not confirm your grade on this card. Choose again.");
  expect(has("Dull")).toBe(true);
});

test("hiding the page while the first save is in flight never sends the second choice if the first save fails", async () => {
  await press("Keep");
  let rejectFirst!: () => void;
  jest.mocked(adminFetch).mockImplementationOnce(
    (_path, _secret, init = {}) => {
      const { market_id, label } = JSON.parse(String(init.body));
      sent.push(`${market_id} ${label}`);
      return new Promise<Response>((_res, rej) => {
        rejectFirst = () => rej(new TypeError("Failed to fetch"));
      });
    },
  );
  await press("Dull");
  expect(sent).toEqual(["1 keep"]);
  await putAway(true);
  await act(async () => rejectFirst());
  expect(sent).toEqual(["1 keep"]);
  expect(labels()).toEqual([]);
  expect(alert()).toBe(AGAIN);
});

test("when the page stays visible the second choice remains held so Back can change it", async () => {
  await press("Keep");
  hold = () => {};
  await press("Dull");
  const go = hold as () => void;
  hold = null;
  await act(async () => go());
  expect(sent).toEqual(["1 keep"]);
  expect(labels()).toEqual(["1 keep"]);
  await press("← Back");
  expect(line()).toBe("You chose Dull. Tap another to change it.");
  await press("Great");
  await press("Finish now");
  expect(labels()).toEqual(["1 keep", "2 great"]);
});

const hiddenMatrix: Array<{
  targetCard: 2 | 3;
  preceding: "ordinary" | "back-change" | "skip-then-back";
}> = [
  { targetCard: 2, preceding: "ordinary" },
  { targetCard: 2, preceding: "back-change" },
  { targetCard: 2, preceding: "skip-then-back" },
  { targetCard: 3, preceding: "ordinary" },
  { targetCard: 3, preceding: "back-change" },
  { targetCard: 3, preceding: "skip-then-back" },
];

test.each(hiddenMatrix)(
  "hiding while the preceding save is in flight sends card $targetCard once after $preceding, omits it from next draw, and sends no duplicates on return",
  async ({ targetCard, preceding }) => {
    const expectedPrior: string[] = [];
    if (targetCard === 3) {
      await press("Keep");
      expectedPrior.push("1 keep");
    }
    const priorCard = targetCard - 1;
    if (preceding === "ordinary") {
      await press("Keep");
      expectedPrior.push(`${priorCard} keep`);
    } else if (preceding === "back-change") {
      await press("Keep");
      await press("← Back");
      await press("Great");
      expectedPrior.push(`${priorCard} great`);
    } else {
      await press("Skip");
      await press("← Back");
      await press("Great");
      expectedPrior.push(`${priorCard} great`);
    }

    hold = () => {};
    await press("Dull");
    expect(sent).toEqual(expectedPrior);
    await putAway(true);
    const go = hold as () => void;
    hold = null;
    await act(async () => go());

    const expectedAll = [...expectedPrior, `${targetCard} dull`];
    expect(sent).toEqual(expectedAll);
    expect(labels()).toEqual(expectedAll);

    const draw = await (await server()).json();
    expect(draw.items.map((c: { market_id: number }) => c.market_id)).toEqual(
      targetCard === 2 ? [3] : [],
    );
    if (targetCard === 3) {
      expect(text()).toContain("Round complete");
      expect(text()).toContain("Answered this round3");
    } else {
      expect(text()).toContain("3 of 3");
    }

    await putAway(false);
    await putAway(true);
    expect(sent).toEqual(expectedAll);
  },
);

test("hiding while card 2 save is in flight preserves uncertainty if final card 3 reply is lost and allows retry", async () => {
  await press("Keep");
  await press("Keep");
  hold = () => {};
  await press("Dull");
  expect(sent).toEqual(["1 keep", "2 keep"]);
  await putAway(true);
  trouble = "lost";
  const go = hold as () => void;
  hold = null;
  await act(async () => go());

  expect(sent).toEqual(["1 keep", "2 keep", "3 dull"]);
  expect(labels()).toEqual(["1 keep", "2 keep"]);
  expect(alert()).toBe(AGAIN);
  expect(text()).toContain("3 of 3");

  await putAway(false);
  await press("Dull");
  expect(alert()).toBeNull();
  expect(labels()).toEqual(["1 keep", "2 keep", "3 dull"]);
  await press("Finish now");
  expect(text()).toContain("Round complete");
  expect(text()).toContain("Answered this round3");
  expect(sent).toEqual(["1 keep", "2 keep", "3 dull", "3 dull"]);
});

test.each([2, 3] as const)(
  "hiding while a refused prior save (409) is in flight still sends card %i once, omits it from next draw, and sends no duplicates on return",
  async (targetCard) => {
    if (targetCard === 3) await press("Keep");
    await press("Keep");
    const priorCard = targetCard - 1;
    changed.add(priorCard);

    hold = () => {};
    await press("Dull");
    await putAway(true);
    const go = hold as () => void;
    hold = null;
    await act(async () => go());

    const expectedSent =
      targetCard === 2
        ? ["1 keep", "2 dull"]
        : ["1 keep", "2 keep", "3 dull"];
    const expectedStored =
      targetCard === 2 ? ["2 dull"] : ["1 keep", "3 dull"];
    expect(alert()).toBe(
      "Your last grade was not saved. The card changed or is unavailable, or you already reviewed this story.",
    );
    expect(sent).toEqual(expectedSent);
    expect(labels()).toEqual(expectedStored);

    const draw = await (await server()).json();
    expect(draw.items.map((c: { market_id: number }) => c.market_id)).toEqual(
      targetCard === 2 ? [1, 3] : [2],
    );

    await putAway(false);
    await putAway(true);
    expect(sent).toEqual(expectedSent);
  },
);

test.each([2, 3] as const)(
  "returning to visible before the preceding reply resolves keeps card %i held and editable with Back",
  async (targetCard) => {
    if (targetCard === 3) await press("Keep");
    await press("Keep");
    hold = () => {};
    await press("Dull");
    await putAway(true);
    await putAway(false);
    const go = hold as () => void;
    hold = null;
    await act(async () => go());

    const expectedPrior =
      targetCard === 2 ? ["1 keep"] : ["1 keep", "2 keep"];
    expect(sent).toEqual(expectedPrior);
    expect(labels()).toEqual(expectedPrior);

    if (targetCard === 2) {
      await press("← Back");
    }
    expect(line()).toBe("You chose Dull. Tap another to change it.");
    await press("Great");
    await press(targetCard === 2 ? "Finish now" : "Save and finish");
    expect(labels()).toEqual([...expectedPrior, `${targetCard} great`]);
  },
);

test.each([
  ["Great", "Keep"],
  ["Keep", "Dull"],
  ["Fix", "Keep"],
  ["Dull", "Keep"],
  ["Drop", "Keep"],
] as const)(
  "ignores repeat taps under 300 ms on the next saved card after advancing via %s, then accepts at 300+ ms",
  async (btn, card2Label) => {
    // Save card 1 (btn) and card 2 (card2Label); hold card 3 ("Fix").
    await press(btn);
    await press(card2Label);
    await press("Fix");
    // Step back to card 1 (saved).
    await press("← Back");
    await press("← Back");
    await press("← Back");
    expect(text()).toContain("1 of 3");
    // Re-tap card 1's selected button to advance to saved card 2.
    await press(btn);
    expect(text()).toContain("2 of 3");
    const sentBefore = sent.length;

    // 50, 150, 299 ms after advancing must all be ignored.
    for (const delta of [50, 100, 149]) {
      clock += delta;
      await act(async () => button(btn).click());
      expect(sent).toHaveLength(sentBefore);
      expect(stored.get(2)).toBe(card2Label.toLowerCase());
      expect(text()).toContain("2 of 3");
    }

    // At 300 ms (1 ms after 299 ms), the deliberate tap is accepted.
    clock += 1;
    await act(async () => button(btn).click());
    expect(sentMeta.at(-1)).toEqual({
      market_id: 2,
      label: btn.toLowerCase(),
      revise: true,
    });
    expect(stored.get(2)).toBe(btn.toLowerCase());
    expect(earlierAnswers.get(2)).toEqual([card2Label.toLowerCase()]);
  },
);

test("accepts a deliberate saved-card revision tap at 350 ms after advancing", async () => {
  await press("Keep");
  await press("Dull");
  await press("Fix");
  await press("← Back");
  await press("← Back");
  await press("← Back");
  await press("Keep");
  expect(text()).toContain("2 of 3");

  clock += 350;
  await act(async () => button("Keep").click());
  expect(sentMeta.at(-1)).toEqual({
    market_id: 2,
    label: "keep",
    revise: true,
  });
  expect(stored.get(2)).toBe("keep");
  expect(earlierAnswers.get(2)).toEqual(["dull"]);
});

test.each([
  ["Great", "Keep"],
  ["Keep", "Dull"],
  ["Fix", "Keep"],
  ["Dull", "Keep"],
  ["Drop", "Keep"],
] as const)(
  "hiding while a card 1 revision to %s is in flight flushes held card 2 once when the revision resolves",
  async (reviseTo, initialCard1) => {
    await press(initialCard1);
    await press("Dull");
    // Step back twice to saved card 1.
    await press("← Back");
    await press("← Back");
    expect(text()).toContain("1 of 3");

    hold = () => {};
    await press(reviseTo);
    expect(sent).toEqual([`1 ${initialCard1.toLowerCase()}`, `1 ${reviseTo.toLowerCase()}`]);

    await putAway(true);
    const go = hold as () => void;
    hold = null;
    await act(async () => go());

    const expectedSent = [
      `1 ${initialCard1.toLowerCase()}`,
      `1 ${reviseTo.toLowerCase()}`,
      "2 dull",
    ];
    expect(alert()).toBeNull();
    expect(sent).toEqual(expectedSent);
    expect(labels()).toEqual([`1 ${reviseTo.toLowerCase()}`, "2 dull"]);
    expect(earlierAnswers.get(1)).toEqual([initialCard1.toLowerCase()]);

    // Returning and hiding again sends zero duplicates.
    await putAway(false);
    await putAway(true);
    expect(sent).toEqual(expectedSent);
  },
);

test("returning to visible before an in-flight revision resolves keeps held card 2 editable", async () => {
  await press("Keep");
  await press("Dull");
  await press("← Back");
  await press("← Back");
  hold = () => {};
  await press("Great");
  await putAway(true);
  await putAway(false);
  const go = hold as () => void;
  hold = null;
  await act(async () => go());

  expect(sent).toEqual(["1 keep", "1 great"]);
  expect(labels()).toEqual(["1 great"]);
  expect(text()).toContain("2 of 3");
  expect(line()).toBe("You chose Dull. Tap another to change it.");
  await press("Fix");
  await press("Finish now");
  expect(labels()).toEqual(["1 great", "2 fix"]);
});

test.each([
  ["direct navigation during revision", "unmount"],
  ["hide followed by navigation during revision", "hide-then-unmount"],
  ["staying to finish (control)", "stay"],
  ["hiding alone (control)", "hide"],
] as const)("flushes held card 2 once without duplicating card 1 revision on %s (#16314)", async (_label, mode) => {
  await press("Keep");
  await press("Fix");
  expect(labels()).toEqual(["1 keep"]);

  await press("← Back");
  await press("← Back");
  expect(chosen()).toEqual(["Keep"]);

  hold = () => {};
  await press("Great");
  expect(sentMeta).toEqual([
    { market_id: 1, label: "keep", revise: false },
    { market_id: 1, label: "great", revise: true },
  ]);

  if (mode === "hide-then-unmount" || mode === "hide") {
    await putAway(true);
  }
  if (mode === "unmount" || mode === "hide-then-unmount") {
    await act(async () => {
      root.unmount();
    });
  }

  // Release the in-flight card 1 revision reply and settle the follow-up flush.
  const go = hold as () => void;
  hold = null;
  await act(async () => {
    go();
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
  });

  if (mode === "stay") {
    // Staying mounted keeps card 2 held until Finish now is tapped.
    expect(labels()).toEqual(["1 great"]);
    expect(sentMeta).toEqual([
      { market_id: 1, label: "keep", revise: false },
      { market_id: 1, label: "great", revise: true },
    ]);
    await press("Finish now");
  }

  expect(labels()).toEqual(["1 great", "2 fix"]);
  expect(earlierAnswers.get(1)).toEqual(["keep"]);
  expect(sentMeta).toEqual([
    { market_id: 1, label: "keep", revise: false },
    { market_id: 1, label: "great", revise: true },
    { market_id: 2, label: "fix", revise: false },
  ]);

  if (mode === "hide") {
    // Returning visible and hiding again after the hidden flush must not send duplicates.
    await putAway(false);
    await putAway(true);
    expect(sentMeta).toHaveLength(3);
  }
});

const forwardMatrix: Array<[number, string, "unmount" | "hide-then-unmount" | "hide" | "stay"]> = [];
for (const roundLength of [2, 3, 4]) {
  for (const choiceLabel of ["Great", "Keep", "Fix", "Dull", "Drop"]) {
    for (const mode of ["unmount", "hide-then-unmount", "hide", "stay"] as const) {
      forwardMatrix.push([roundLength, choiceLabel, mode]);
    }
  }
}

test.each(forwardMatrix)(
  "ordinary forward answers flush card 2 once during card 1 save (len=%i, choice=%s, mode=%s) (#16314)",
  async (roundLength, choiceLabel, mode) => {
    const choiceValue = choiceLabel.toLowerCase();

    // Restart with the requested round length (2, 3, or 4 invented cards).
    await act(async () => {
      root.unmount();
    });
    activeCards = makeCards(roundLength);
    root = createRoot(host);
    await mount();
    await press("Start round");

    // Answer card 1 (held locally), then answer card 2 ~1s later without Back.
    // The second tap triggers card 1's save while hold keeps it in flight.
    await press("Keep");
    expect(labels()).toEqual([]);

    hold = () => {};
    await press(choiceLabel);
    expect(sentMeta).toEqual([{ market_id: 1, label: "keep", revise: false }]);
    expect(labels()).toEqual(["1 keep"]);

    if (mode === "hide-then-unmount" || mode === "hide") {
      await putAway(true);
    }
    if (mode === "unmount" || mode === "hide-then-unmount") {
      await act(async () => {
        root.unmount();
      });
    }

    // Release card 1's in-flight save reply and settle the follow-up flush.
    const go = hold as () => void;
    hold = null;
    await act(async () => {
      go();
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });

    if (mode === "stay") {
      // Staying mounted keeps card 2 held until Finish now is tapped.
      expect(labels()).toEqual(["1 keep"]);
      expect(sentMeta).toEqual([{ market_id: 1, label: "keep", revise: false }]);
      await press("Finish now");
    }

    expect(labels()).toEqual(["1 keep", `2 ${choiceValue}`]);
    expect(earlierAnswers.size).toBe(0);
    expect(sentMeta).toEqual([
      { market_id: 1, label: "keep", revise: false },
      { market_id: 2, label: choiceValue, revise: false },
    ]);

    // Next server draw must omit both saved cards.
    const nextDraw = await (await server({})).json();
    expect(nextDraw.items.map((item: { market_id: number }) => item.market_id)).toEqual(
      Array.from({ length: roundLength - 2 }, (_, idx) => idx + 3),
    );

    if (mode === "hide") {
      // Returning visible and hiding again sends zero duplicates.
      await putAway(false);
      await putAway(true);
      expect(sentMeta).toHaveLength(2);
    }
  },
);
