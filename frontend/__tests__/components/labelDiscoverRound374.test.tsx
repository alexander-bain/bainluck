/** @jest-environment jsdom */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import Page from "@/app/grade/label/page";
import { adminFetch } from "@/lib/adminFetch";

const mockSession = {
  mode: "account", accessLevel: "owner", displayName: "Owner", secret: "fixture", clearSecret: jest.fn(),
};
jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) => children,
  useAdminAuth: () => mockSession,
}));
jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(), useScrollDepth: jest.fn(), useEngagementTime: jest.fn(),
}));
jest.mock("@/lib/ranking/otherGradingInbox373", () => ({
  OTHER_GRADING_PROBE_TIMEOUT_MS: 2000,
  loadWaitingAdminGradingRows: async () => ({ rows: [], failedCount: 0 }),
}));
jest.mock("@/lib/adminFetch", () => ({
  adminFetch: jest.fn(),
  adminFetchJSON: (url: string) => mockGet(url),
}));

let discoverFinished: boolean | undefined;
const mockGet = async (url: string) => {
  if (url.includes("search-eval")) return { total: 6, graded: 2, items: [] };
  if (url.includes("/progress")) return {
    personal: {
      label: "You", facts: { total: 4, correct: 3 }, consistency: { total: 0, correct: 0 },
      pending: 0, held: 0, effects: [], earnings: null, settlement_id: null,
    }, helpers: [],
  };
  return { batches: [], inbox_order: [
    ...(discoverFinished === undefined ? [] : [{
      id: "discover", title: "Discover cards", place: 1, start_here: !discoverFinished,
      record_only: false, finished: discoverFinished,
    }]),
    { id: "searches", place: 2, start_here: discoverFinished, record_only: false },
  ] };
};

const endpoint = "/api/admin/ranking-judgments/discover-round";
const request = jest.mocked(adminFetch);
const response = (body: unknown, status = 200) =>
  ({ ok: status === 200, status, json: async () => body }) as Response;
const cards = [
  ["Inlet City opens the harbor by spring", "top", 3],
  ["A second ferry comes to Port Lark", "edge", 14],
  ["Moonberry wins best short film", "random", 52],
].map(([name, selection_reason, rank], index) => ({
  name, selection_reason, rank, market_id: index + 1, id: index + 1, card_fingerprint: "stamp-" + index,
  type: "futures", item_type: "futures", category: "News", source: "Archive",
  hook_description: null, image_url: null, rendered_probability: 0.624, top_outcomes: [
    { name: "Yes", probability: 0.624, rendered_percent: 62 },
    { name: "No", probability: 0.376, rendered_percent: 38 },
  ],
}));
const choices = ["Great", "Keep", "Fix", "Dull", "Drop"].map(label => ({
  label, value: label.toLowerCase(), hint: "Sample hint",
}));
const deck = { choices, items: cards, total: 12, held_back: 2 };
function receipt(label: string, id = 41) {
  return { status: "ok", label, id, total: 13, held_back: 3 };
}

let host: HTMLDivElement;
let root: Root;
const row = () => host.querySelector<HTMLButtonElement>('[data-testid="label-inbox-discover"]');
const text = () => host.querySelector("dialog")?.textContent;
function button(title: string) {
  const target = Array.from(host.querySelectorAll("dialog button")).find((b) => b.firstChild?.textContent === title);
  if (!(target instanceof HTMLButtonElement)) throw new Error("Button missing: " + title);
  return target;
}
/** One tap, a second after the last one. The page ignores the second tap of a double tap. */
let clock = 0;
async function click(title: string) {
  clock += 1000;
  await act(async () => button(title).click());
}
async function mount() {
  await act(async () => root.render(<Page />));
}
async function open() {
  await mount();
  await act(async () => row()!.click());
}
async function start(data: unknown = deck) {
  await open();
  request.mockResolvedValueOnce(response(data));
  await click("Start round");
}

beforeAll(() => {
  (globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  window.scrollTo = jest.fn();
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () { this.open = false; };
});
beforeEach(() => {
  jest.spyOn(Date, "now").mockImplementation(() => clock);
  request.mockReset();
  discoverFinished = false;
  Object.assign(mockSession, { mode: "account", accessLevel: "owner", secret: "fixture" });
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  jest.restoreAllMocks();
});

test("only the owner can open the row, and opening the guide does not draw a round", async () => {
  for (const accessLevel of ["admin", "labeler", "reader"]) {
    mockSession.accessLevel = accessLevel;
    await mount();
    expect(row()).toBeNull();
  }
  mockSession.mode = "secret";
  mockSession.accessLevel = "owner";
  await mount();
  expect(row()).toBeNull();
  mockSession.mode = "account";
  await open();
  expect(row()?.textContent).toContain("Discover cards");
  expect(row()?.closest('[data-testid="label-inbox-waiting"]')).not.toBeNull();
  expect(host.textContent).not.toContain("Nothing waiting right now.");
  expect(host.textContent).not.toContain("Start cards");
  expect(text()).toContain("Drop records a grade");
  expect(request).not.toHaveBeenCalled();
  await click("Back to inbox");
  expect(host.querySelector("dialog")).toBeNull();
  expect(host.textContent).toContain("Searches");
});

test("a short draw stays short, echoes the served rank and fingerprint, then stops and draws fresh", async () => {
  await start();
  expect(request).toHaveBeenCalledWith(endpoint, expect.any(String), expect.objectContaining({ cache: "no-store" }));
  expect(text()).toContain("In today’s top 10");
  expect(text()).toContain("1 of 3");
  expect(text()).toContain("62%");
  await click("Great");
  // It goes out with the next card, so Back can still change it.
  expect(request).toHaveBeenCalledTimes(1);
  expect(text()).toContain("You chose Great. Tap Back to change it.");
  expect(text()).toContain("The ranker is unsure");
  request.mockResolvedValueOnce(response(receipt("great")));
  await click("Skip");
  expect(request.mock.calls[1][2]?.method).toBe("POST");
  expect(JSON.parse(String(request.mock.calls[1][2]?.body))).toEqual({
    market_id: 1, card_fingerprint: "stamp-0", rank_seen: 3, label: "great",
  });
  expect(text()).toContain("Picked at random");
  await click("Finish now");
  expect(text()).toContain("Answered this round1");
  expect(text()).toContain("Skipped this round1");
  expect(text()).toContain("Discover judgments stored13");
  expect(text()).toContain("Held back for testing3");
  expect(request).toHaveBeenCalledTimes(2);
  request.mockResolvedValueOnce(response({ ...deck, items: [] }));
  await click("Start a fresh round");
  expect(request).toHaveBeenCalledTimes(3);
  expect(text()).toContain("No new cards");
  expect(text()).toContain("Answered this round0");
});

test("skip the opener, finish early and start again without that market for this inbox visit", async () => {
  await start();
  await click("Skip");
  await click("Finish now");
  expect(text()).toContain("Skipped this round1");
  const changed = { ...cards[0], card_fingerprint: "changed", rank: 5 };
  request.mockResolvedValueOnce(response({ ...deck, items: [changed, cards[1], cards[2]] }));
  await click("Start a fresh round");
  expect(text()).toContain("1 of 2");
  expect(text()).toContain(cards[1].name);
  expect(text()).not.toContain(cards[0].name);
  await click("Skip");
  await click("Finish now");
  await click("Back to inbox");
  await start();
  expect(text()).toContain("1 of 1");
  expect(text()).toContain(cards[2].name);
  await click("Skip");
  request.mockResolvedValueOnce(response(deck));
  await click("Start a fresh round");
  expect(text()).toContain("No new cards");
  expect(text()).toContain("Skipped this round0");
  expect(text()).toContain("Answered this round0");
  expect(request).toHaveBeenCalledTimes(4);
  expect(request.mock.calls.every(([, , options]) => !options?.method || options.method === "GET")).toBe(true);

  mockSession.accessLevel = "reader";
  await mount();
  mockSession.accessLevel = "owner";
  await start();
  expect(text()).toContain("1 of 3");
  expect(text()).toContain(cards[0].name);
});

test.each(choices)("the served $label is only a grade", async ({ label, value }) => {
  await start();
  expect(text()).not.toMatch(/Kill|Undo|Hide from everyone/);
  await click(label);
  request.mockResolvedValueOnce(response(receipt(value)));
  await click("Finish now");
  expect(JSON.parse(String(request.mock.calls[1][2]?.body))).toEqual({
    market_id: 1, card_fingerprint: "stamp-0", rank_seen: 3, label: value,
  });
  expect(text()).toContain("Answered this round1");
  expect(request).toHaveBeenCalledTimes(2);
});

test.each([receipt("keep"), receipt("drop", 0), { ...receipt("drop"), held_back: 999 }])(
  "a malformed receipt cannot advance the round", async (data) => {
    await start();
    await click("Drop");
    request.mockResolvedValueOnce(response(data));
    await click("Keep");
    expect(text()).toContain("Could not confirm");
    expect(text()).toContain("2 of 3");
  },
);

test.each([
  "This card changed. No answer was stored.",
  "You already reviewed this story.",
  "This card is no longer available.",
])("a 409 is said, is not counted as an answer, and does not stop the round: %s", async (detail) => {
  const message = "Your last grade was not saved. The card changed or is unavailable, or you already reviewed this story.";
  await start();
  await click("Keep");
  request.mockResolvedValueOnce(response({ detail }, 409));
  await click("Skip");
  expect(text()).toContain(message);
  expect(text()).toContain("3 of 3");
  await click("Finish now");
  expect(text()).toContain("Answered this round0");
  expect(text()).toContain("Not saved1");
  expect(request).toHaveBeenCalledTimes(2);
});

test.each([
  { ...deck, items: [{ ...cards[0], name: "<missing>" }] },
  { ...deck, items: [{ ...cards[0], card_fingerprint: "" }] },
  { ...deck, choices: [] },
  { ...deck, choices: [choices[1], ...choices.slice(1)] },
  { ...deck, choices: [{ ...choices[0], label: "Drop" }, ...choices.slice(1)] },
  { ...deck, items: [{ ...cards[0], selection_reason: "other" }] },
  { ...deck, items: [cards[0], cards[0]] },
  { ...deck, held_back: 15 },
  { ...deck, items: Array.from({ length: 5 }, (_, i) => ({ ...cards[2], id: i + 1, market_id: i + 1 })) },
])("a malformed or padded round is unavailable, not an empty or gradeable set", async (data) => {
  await start(data);
  expect(text()).toContain("Could not load a verified round");
  expect(text()).not.toContain("No new cards");
  expect(text()).not.toContain("1 of");
});

test("a renewed session keeps the same round and a role change removes it", async () => {
  await start();
  mockSession.secret = "renewed";
  await mount();
  expect(text()).toContain("1 of 3");
  await click("Dull");
  let finish!: (res: Response) => void;
  request.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
  await click("Keep");
  expect(button("Dull").disabled).toBe(true);
  await click("Dull");
  expect(request).toHaveBeenCalledTimes(2);
  expect(request.mock.calls[1][1]).toBe("renewed");
  mockSession.accessLevel = "admin";
  await mount();
  expect(row()).toBeNull();
  expect(text()).toBeUndefined();
  // A grade that is on its way is not cut off.
  expect(request.mock.calls[1][2]?.signal?.aborted).toBe(false);
  expect(request).toHaveBeenCalledTimes(2);
  await act(async () => finish(response(receipt("dull"))));
  expect(text()).toBeUndefined();
});

test("all five fingerprinted outcomes and their served percentages are shown before a Keep vote", async () => {
  const top_outcomes = ["Blue sail", "Teal star", "Mint fin", "Sky pearl", "Gold sail"].map(
    (name) => ({ name, probability: 0.196, rendered_percent: 20 }),
  );
  await start({ ...deck, items: [{ ...cards[2], top_outcomes, rendered_probability: 0.196 }] });
  expect(text()).toContain("Gold sail");
  expect(host.querySelectorAll('[data-testid="card-outcome-percent"]')).toHaveLength(5);
  await click("Keep");
  request.mockResolvedValueOnce(response(receipt("keep")));
  await click("Save and finish");
  expect(JSON.parse(String(request.mock.calls[1][2]?.body))).toMatchObject({
    market_id: 3, rank_seen: 52, label: "keep",
  });
  expect(text()).toContain("Answered this round1");
});

test("a missing Discover slot does not create a local row", async () => {
  discoverFinished = undefined;
  await mount();
  expect(row()).toBeNull();
});

test("the server moves the row after a save and keeps it openable until the next day", async () => {
  await start();
  expect(row()?.textContent).toContain("Start here");
  request.mockResolvedValueOnce(response(receipt("great")));
  await click("Great");
  await click("Finish now");
  discoverFinished = true;
  await click("Back to inbox");
  expect(row()?.closest('[data-testid="label-inbox-finished"]')).not.toBeNull();
  expect(row()?.textContent).not.toContain("Start here");
  await act(async () => row()!.click());
  expect(text()).toContain("Start round");
  discoverFinished = false;
  await click("Back to inbox");
  expect(row()?.closest('[data-testid="label-inbox-waiting"]')).not.toBeNull();
});

test("skipping alone leaves the row waiting", async () => {
  await start();
  await click("Skip");
  await click("Finish now");
  await click("Back to inbox");
  expect(row()?.textContent).toContain("Start here");
});

test("the main start action opens the linked set carrying the mark", async () => {
  await mount();
  const start = host.querySelector<HTMLButtonElement>('[data-testid="label-linked-start"]');
  expect(start?.textContent).toContain("Discover cards");
  await act(async () => start!.click());
  expect(text()).toContain("Start round");
  discoverFinished = true;
  await click("Back to inbox");
  const next = host.querySelector('[data-testid="label-linked-start"]');
  expect(next?.textContent).toContain("Searches");
  expect(next?.getAttribute("href")).toBe("/grade/search");
});
