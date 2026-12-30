/** @jest-environment jsdom */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import LabelPage from "@/app/grade/label/page";
import LabelProgress from "@/components/admin/LabelProgress";
import { adminFetchJSON, adminFetch } from "@/lib/adminFetch";
import { batchesPath } from "@/lib/ranking/unifiedLabelSession";

let mockUid = "first";
let mockRole = "owner";
let mockSession = "signed-in";
jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => ({ user: { uid: mockUid } }),
}));
jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true, default: ({ children }: { children: React.ReactNode }) => children,
  useAdminAuth: () => ({ mode: "account", accessLevel: mockRole, secret: mockSession, displayName: "Reviewer" }),
}));
jest.mock("@/hooks", () => ({
  usePageTracking: () => {}, useScrollDepth: () => {}, useEngagementTime: () => {},
}));
jest.mock("@/lib/discoverInteractions", () => ({ setDiscoverLearningGate: () => {} }));
jest.mock("@/lib/ranking/otherGradingInbox373", () => ({
  OTHER_GRADING_PROBE_TIMEOUT_MS: 2000,
  loadWaitingAdminGradingRows: async () => ({ rows: [], failedCount: 0 }),
}));
jest.mock("@/lib/adminFetch", () => ({
  adminFetchJSON: jest.fn(), adminFetch: jest.fn(), isAdminAuthError: () => false,
}));
const read = jest.mocked(adminFetchJSON);
const write = jest.mocked(adminFetch);
const sample = (word: string) => ({ cents: word.length ** 2 });
const formatted = (word: string) =>
  new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format(sample(word).cents / 100);
const draftRevision = "a".repeat(64);
const kinds = [{ key: "compare", label: "Compare cards" }, { key: "claim", label: "Check a claim" }];
const generated = () => {
  const digits = Array.from(crypto.getRandomValues(new Uint16Array(2))).join("");
  const decimal = (tag: string) => String(tag.length) + "." + digits;
  return {
    rates: Object.fromEntries(kinds.map(({ key }) => [key, decimal(key)])),
    daily_cap: decimal("cap"), catch_bonus: decimal("bonus"),
    minimum_checks: String("entries".length), recent_checks: String("window".length),
    zero_percent: decimal("low"), full_percent: decimal("higher"),
    start_day: new Date(Date.UTC(2000 + digits.length, 0, 1)).toISOString().slice(0, 10),
  };
};
const receipt = "b".repeat(64);
const detail = {
  since_payment: sample("balance"), ready: sample("past"), counted: 8, checks_correct: 3,
  checks_total: 4, accuracy_applies: true, pending_catches: 1, limit_reached: false,
  provisional: true, unpaid_answers: 0,
};
const base = {
  label: "You", facts: { total: 6, correct: 5 }, consistency: { total: 0, correct: 0 },
  pending: 0, held: 0, effects: [], earnings: null, settlement_id: null,
};
const account = {
  ...base, label: "Other reviewer", settlement_id: "closed-receipt", earning_detail: detail,
  earnings: {
    today: sample("today"), week: sample("week"), all_time: sample("lifetime"),
    since_payment: detail.since_payment, unpaid: detail.since_payment, last_paid_at: null, by_kind: [],
  },
  hourly: [{ kind: "Compare cards", per_hour: sample("hour") }, { kind: "Charts", per_hour: null }],
  catches: [{ kind: "Check a claim", receipt, day: "2024-02-01", answer: "fix", note: "Check the boat’s arrival date." }],
  terms_editor: { revision: draftRevision, values: null },
};
const shared = { revision: draftRevision, kinds, values: null };
const ownerData = { personal: base, helpers: [account], plan_editor: shared };
const response = (body: unknown, status = 200) =>
  ({ status, ok: status === 200, json: async () => body }) as Response;

let host: HTMLDivElement;
let root: Root;
beforeEach(() => {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  jest.spyOn(window, "scrollTo").mockImplementation(() => {});
  mockUid = "first";
  mockRole = "owner";
  mockSession = "signed-in";
  read.mockReset();
  write.mockReset();
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  jest.restoreAllMocks();
});
const mount = () => act(async () => root.render(<LabelProgress expanded />));
function button(name: string) {
  const target = Array.from(host.querySelectorAll("button")).find((b) => b.textContent?.startsWith(name));
  if (!target) throw Error("Expected action missing");
  return target;
}
const click = (name: string) => act(async () => button(name).click());
function fill(input: HTMLInputElement, value: string) {
  act(() => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}
const fields = () => Array.from(host.querySelectorAll<HTMLInputElement>("fieldset input"));
function populate(values: ReturnType<typeof generated>) {
  const inputs = fields();
  const sequence = [...Object.values(values.rates), values.minimum_checks, values.recent_checks,
    values.zero_percent, values.full_percent, values.daily_cap, values.catch_bonus, values.start_day];
  expect(inputs).toHaveLength(sequence.length);
  sequence.forEach((value, i) => fill(inputs[i], value));
  return inputs;
}

test.each([200, 409, 422])("one shared editor preserves exact values and refreshes on HTTP %i", async (status) => {
  const values = generated();
  read.mockResolvedValue(ownerData);
  write.mockResolvedValue(response({ status: "ok", detail: values.rates.claim }, status));
  await mount();
  expect(host.textContent).not.toContain("Save private draft");
  expect(Array.from(host.querySelectorAll("button")).filter((b) => b.textContent?.includes("Set up pay"))).toHaveLength(1);
  await click("Set up pay for all helpers");
  expect(fields().every((input) => input.value === "" && input.autocomplete === "off")).toBe(true);
  const inputs = populate(values);
  expect(button("Refresh progress").disabled).toBe(true);
  expect(button("Record as paid").disabled).toBe(true);
  expect(button("Mark as a good catch").disabled).toBe(true);
  expect(button("Save shared settings").disabled).toBe(false);
  const effect = button("Save shared settings").getAttribute("aria-describedby");
  expect(document.getElementById(effect!)?.textContent).toContain("Earlier answers keep their original terms.");
  for (const [field, invalid] of [[0, ""], [1, values.rates.claim + "e"], [2, values.catch_bonus],
    [3, "-"], [4, values.full_percent], [5, values.full_percent + " "], [7, ""], [8, ""]] as const) {
    const initial = inputs[field].value;
    fill(inputs[field], invalid);
    expect(button("Save shared settings").disabled).toBe(true);
    fill(inputs[field], initial);
  }
  fill(inputs[6], "");
  await click("Save shared settings");
  expect(write).toHaveBeenCalledTimes(1);
  const [url, , request] = write.mock.calls[0];
  expect(url).toBe("/api/admin/ranking/label/plan");
  expect(request).toMatchObject({ method: "POST", cache: "no-store" });
  expect(JSON.parse(String(request?.body))).toEqual({ revision: draftRevision, values: { ...values, daily_cap: null } });
  expect(read).toHaveBeenCalledTimes(2);
  expect(host.textContent).toContain(status === 200 ? "Shared settings saved" : status === 409 ? "changed elsewhere" : "Could not confirm");
  expect(host.innerHTML + JSON.stringify(localStorage) + JSON.stringify(sessionStorage)).not.toContain(values.rates.claim);
});

test("saved settings can be edited once for every helper and no prior answer is sent", async () => {
  const values = generated();
  read.mockResolvedValue({ ...ownerData, plan_editor: { ...shared, values } });
  write.mockResolvedValue(response({ status: "ok" }));
  await mount();
  await click("Edit shared pay settings");
  expect(fields()[0].value).toBe(values.rates.compare);
  expect(button("Save shared settings").disabled).toBe(true);
  const replacement = generated().rates.compare + "7";
  fill(fields()[0], replacement);
  mockSession = "renewed";
  await mount();
  expect(fields()[0].value).toBe(replacement);
  await click("Save shared settings");
  expect(write.mock.calls[0][1]).toBe(mockSession);
  expect(JSON.parse(String(write.mock.calls[0][2]?.body))).toEqual({
    revision: draftRevision, values: { ...values, rates: { ...values.rates, compare: replacement } },
  });
});

test.each(["admin", "labeler"])("%s cannot see other helpers, terms, notes or settlement controls", async (role) => {
  mockRole = role;
  read.mockResolvedValue({ ...ownerData, personal: account });
  await mount();
  expect(host.textContent).not.toMatch(/Set up pay|Mark as a good catch|Record as paid|Earnings per hour/);
  expect(host.innerHTML).not.toContain(receipt);
  expect(host.textContent).not.toContain(account.catches[0].note);
  expect(write).not.toHaveBeenCalled();
});

test("an old individual offer cannot reopen the retired form when the shared editor is absent", async () => {
  read.mockResolvedValue({ personal: base, helpers: [account] });
  await mount();
  expect(host.textContent).not.toMatch(/Earnings are unavailable|Private pay settings|Save private draft|minimum multiplier|Set up pay/i);
  expect(host.textContent).not.toContain("0 answers awaiting review");
  expect(host.textContent).toContain("Check a claim · Feb 1, 2024 · Fix");
  expect(host.textContent).not.toContain(account.catches[0].day);
  expect(host.textContent).toContain("Already final, through yesterday");
  expect(host.textContent).toContain("Only today’s pay can change");
  expect(host.querySelector("input")).toBeNull();
  expect(write).not.toHaveBeenCalled();
});

test.each([0, 1, 2])("owner progress uses the pending note count (%i)", async (pending_catches) => {
  read.mockResolvedValue({ ...ownerData, helpers: [{ ...account, earning_detail: { ...detail, pending_catches } }] });
  await mount();
  expect(host.textContent).toContain("Already final, through yesterday");
  if (!pending_catches) expect(host.textContent).not.toMatch(/notes? waiting for review/);
  else expect(host.textContent).toContain(pending_catches === 1 ? "1 note waiting for review" : "2 notes waiting for review");
});

test("a bad calendar day cannot be mistaken for a different day", async () => {
  const catches = [{ ...account.catches[0], day: "2024-02-31" }];
  read.mockResolvedValue({ ...ownerData, helpers: [{ ...account, catches }] });
  await mount();
  expect(host.textContent).not.toContain("Mark as a good catch");
  expect(host.textContent).not.toContain(catches[0].note);
});

test("unsaved shared changes block payment until discarded and never move to a new account", async () => {
  read.mockResolvedValue(ownerData);
  await mount();
  await click("Set up pay for all helpers");
  const values = generated();
  populate(values);
  expect(button("Record as paid").disabled).toBe(true);
  await click("Discard");
  expect(button("Record as paid").disabled).toBe(false);
  await click("Set up pay for all helpers");
  expect(fields().every((input) => !input.value)).toBe(true);
  populate(values);
  mockUid = "another";
  mockSession = "another-session";
  await mount();
  expect(host.innerHTML).not.toContain(values.rates.compare);
  expect(fields()).toHaveLength(0);
  expect(write).not.toHaveBeenCalled();
});

test("a malformed plan never falls back to a private editor and a stale receipt cannot settle", async () => {
  read.mockResolvedValue({ ...ownerData, plan_editor: { ...shared, kinds: [...kinds, kinds[0]] } });
  await mount();
  expect(host.textContent).toContain("Shared pay settings unavailable");
  expect(host.textContent).not.toContain("Set up pay");
  await click("Record as paid");
  expect(host.textContent).toContain("the full " + formatted("past"));
  expect(host.textContent).not.toContain("the full " + formatted("balance"));
  write.mockResolvedValue(response({}, 409));
  await click("Yes, record payment");
  expect(host.textContent).toContain("balance changed");
  expect(read).toHaveBeenCalledTimes(2);
});

test("payment covers only closed days, with hourly feedback and no amount submitted", async () => {
  read.mockResolvedValueOnce(ownerData).mockResolvedValue({ ...ownerData, helpers: [{ ...account,
    earning_detail: { ...detail, ready: sample("") },
  }] });
  write.mockResolvedValue(response({ status: "ok" }));
  await mount();
  expect(host.textContent).toContain("Ready to record · " + formatted("past"));
  expect(host.textContent).toContain(formatted("hour") + " per hour");
  expect(host.textContent).toContain("Not enough time recorded");
  await click("Record as paid");
  expect(button("Set up pay for all helpers").disabled).toBe(true);
  expect(button("Mark as a good catch").disabled).toBe(true);
  await click("Yes, record payment");
  expect(write.mock.calls[0][0]).toBe("/api/admin/ranking/label/paid");
  expect(JSON.parse(String(write.mock.calls[0][2]?.body))).toEqual({ settlement_id: account.settlement_id });
  expect(host.textContent).toContain("No money was sent");
  expect(host.textContent).not.toContain("Record as paid");
});

test.each([200, 409])("a confirmed catch sends only its receipt and refreshes on HTTP %i", async (status) => {
  read.mockResolvedValueOnce(ownerData).mockResolvedValue({ ...ownerData, helpers: [{ ...account, catches: [] }] });
  write.mockResolvedValue(response({ status: "ok" }, status));
  await mount();
  expect(host.textContent).toContain(account.catches[0].note);
  await click("Mark as a good catch");
  expect(write).toHaveBeenCalledTimes(1);
  expect(write.mock.calls[0][0]).toBe("/api/admin/ranking/label/catch");
  expect(JSON.parse(String(write.mock.calls[0][2]?.body))).toEqual({ receipt });
  expect(host.textContent).toContain(status === 200 ? "Good catch confirmed" : "catch changed");
  expect(host.textContent).not.toContain(account.catches[0].note);
  expect(read).toHaveBeenCalledTimes(2);
});

const card = {
  kind: "keep_fix_drop", prompt: "Would you show this card?",
  card: { title: "Will the ferry arrive by spring?", category: "Travel", outcomes: [], what_to_check: [] },
  choices: ["keep", "fix", "dull", "drop"].map((value) => ({ value, label: value, hint: "Judge this card" })),
};
const set = {
  batch_id: "label-claim-v1", title: "Harbor cards", surface: "discover_claim", question_kind: card.kind,
  intro: "Tell us which cards belong in Discover.", used_for: "Your choices help us decide what to show in Discover.",
  total_items: 2, completed_count: 0, example_count: 0, examples: [], choices: card.choices, instructions: [],
  items: [{ ...card, item_key: "first", position: 1 }, { ...card, item_key: "second", position: 2 }],
};
const strip = () => host.querySelector('[data-testid="earnings-strip"]');
async function helpers() {
  mockRole = "labeler";
  read.mockImplementation(async (url) => {
    if (url.endsWith("/progress")) return { personal: account, helpers: [] };
    if (url === batchesPath(true)) return { grader: "account:first", batches: [set] };
    if (url.includes("/batch/")) return set;
    if (url.includes("/summary")) return { ...set, grader: "account:first", grader_expert: false, done_count: set.total_items, check_performance: {} };
    throw Error("Unexpected read");
  });
  write.mockImplementation(async (_, __, request) => {
    const body = JSON.parse(String(request?.body));
    return response({ status: "ok", grader: "account:first", surface: set.surface, expert: false, ...body, earning_detail: {
      ...detail, since_payment: sample("increased"), limit_reached: true, counted: detail.counted + 1,
      unpaid_answers: body.item_key === "second" ? 1 : 0,
    } });
  });
  await act(async () => root.render(<LabelPage />));
}
test("opening Fix earns nothing until Save Fix, then the next card has the new balance", async () => {
  await helpers();
  await click("Start cards");
  if (host.querySelector('[data-testid="label-pre-card-guide"]')) await click("Start cards");
  const header = strip();
  await click("fix");
  expect(host.querySelector('[data-testid="label-fix-note-panel"]')).not.toBeNull();
  expect(write).not.toHaveBeenCalled();
  expect(header?.textContent).toContain("8 counted");
  await click("Save Fix");
  expect(write).toHaveBeenCalledTimes(1);
  expect(JSON.parse(String(write.mock.calls[0][2]?.body))).toMatchObject({
    item_key: "first", answer: "fix", note: null, elapsed_ms: expect.any(Number),
  });
  expect(strip()).toBe(header);
  expect(header?.textContent).toContain("9 counted");
  expect(host.textContent).toContain("Card 2 of 2");
  expect(host.querySelector('[data-testid="label-fix-note-panel"]')).toBeNull();
});

test("an answer without a rate advances and explains why it was unpaid", async () => {
  await helpers();
  await click("Start cards");
  if (host.querySelector('[data-testid="label-pre-card-guide"]')) await click("Start cards");
  write.mockImplementationOnce(async (_, __, request) => response({
    status: "ok", grader: "account:first", surface: set.surface, expert: false,
    ...JSON.parse(String(request?.body)), earning_detail: { ...detail, missing_rate: true },
  }));
  await click("keep");
  expect(host.textContent).toContain("Card 2 of 2");
  expect(strip()?.textContent).toContain("Saved without pay. No rate for this kind of card.");
  expect(strip()?.textContent).not.toContain("Daily limit reached");
});

test("the same earnings line updates before the next card, shows the limit and keeps visible time only", async () => {
  let now = 0;
  jest.spyOn(document, "hasFocus").mockReturnValue(true);
  jest.spyOn(performance, "now").mockImplementation(() => now);
  await helpers();
  const header = strip();
  expect(header?.textContent).toContain("Estimate " + formatted("balance"));
  expect(header?.textContent).toContain("1 note waiting for review");
  expect(host.textContent).toContain(set.used_for);
  await click("Start cards");
  if (host.querySelector('[data-testid="label-pre-card-guide"]')) await click("Start cards");
  expect(strip()).toBe(header);
  const disclosure = header?.querySelector("button");
  expect(disclosure?.getAttribute("aria-expanded")).toBe("false");
  expect(header?.textContent).toContain("8 counted");
  expect(header?.textContent).not.toContain("note waiting");
  await act(async () => disclosure?.click());
  expect(disclosure?.getAttribute("aria-expanded")).toBe("true");
  expect(header?.textContent).toContain("1 note waiting for review");
  expect(write).not.toHaveBeenCalled();
  now += 900;
  act(() => { window.dispatchEvent(new Event("blur")); });
  now += 4500;
  act(() => { window.dispatchEvent(new Event("focus")); });
  now += 600;
  await click("keep");
  expect(JSON.parse(String(write.mock.calls[0][2]?.body))).toMatchObject({ elapsed_ms: 1500, answer: "keep" });
  expect(host.textContent).toContain("Card 2 of 2");
  expect(strip()).toBe(header);
  expect(header?.textContent).toContain("Estimate " + formatted("increased"));
  expect(disclosure?.getAttribute("aria-expanded")).toBe("false");
  expect(header?.textContent).toContain("Daily limit reached");
  expect(header?.textContent).toContain("saved but unpaid");
  await click("dull");
  expect(strip()).toBe(header);
  expect(header?.textContent).toContain("1 unpaid");
  expect(host.textContent).toContain(set.used_for);
  expect(write).toHaveBeenCalledTimes(2);
});

test("opening a set while progress loads cannot replace a newer limit warning with an old balance", async () => {
  mockRole = "labeler";
  let finish!: () => void;
  const late = new Promise((resolve) => { finish = () => resolve({ personal: account, helpers: [] }); });
  read.mockImplementation(async (url) => {
    if (url.includes("/progress")) return late;
    if (url === batchesPath(true)) return { grader: "account:first", batches: [set] };
    if (url.includes("/batch/")) return set;
    throw Error("Unexpected read");
  });
  write.mockResolvedValue(response({ status: "ok", grader: "account:first", surface: set.surface, expert: false,
    batch_id: set.batch_id, answer: "keep", item_key: "first",
    position: 1, earning_detail: { ...detail, limit_reached: true } }));
  await act(async () => root.render(<LabelPage />));
  await click("Start cards");
  if (host.querySelector('[data-testid="label-pre-card-guide"]')) await click("Start cards");
  expect(read.mock.calls.some(([url]) => url.endsWith("/progress?personal_only=true"))).toBe(true);
  await click("keep");
  await act(async () => finish());
  expect(strip()?.textContent).toContain("Daily limit reached");
  mockUid = "second";
  mockRole = "admin";
  await act(async () => root.render(<LabelPage />));
  expect(strip()).toBeNull();
});

test("Call 407: owner helper card separates from Your progress and shows Pay not set up yet before settings exist", async () => {
  mockRole = "owner";
  const helperMaya = {
    ...base,
    label: "Maya",
    facts: { total: 4, correct: 3 },
    earnings: null,
    settlement_id: null,
    terms_editor: { revision: draftRevision, values: null },
  };
  read.mockResolvedValue({
    personal: { ...base, label: "You", facts: { total: 10, correct: 9 }, pending: 2 },
    helpers: [helperMaya],
    plan_editor: { revision: draftRevision, kinds, values: null },
  });
  await mount();

  const helperCard = host.querySelector('[data-testid="helper-balances-card"]');
  const personalCard = host.querySelector('[data-testid="your-progress-card"]');
  expect(helperCard).not.toBeNull();
  expect(personalCard).not.toBeNull();
  expect(helperCard?.textContent).toContain("Helper balances");
  expect(helperCard?.textContent).not.toContain("Helper balances and your progress");
  expect(helperCard?.textContent).not.toContain("Your progress");
  expect(helperCard?.textContent).not.toContain("9 of 10 facts correct");
  expect(helperCard?.textContent).toContain("Maya");
  expect(helperCard?.textContent).toContain("Pay not set up yet");
  expect(helperCard?.textContent).not.toContain("Balance unavailable");

  expect(personalCard?.textContent).toContain("Your progress");
  expect(personalCard?.textContent).toContain("9 of 10 facts correct");
  expect(personalCard?.textContent).not.toContain("Maya");
});

test.each([true, false])("assigning or pausing practice is scoped to one revision (%s)", async (active) => {
  const revision = "b".repeat(64);
  read.mockResolvedValue({ ...ownerData, helpers: [{ ...account, guess_ideas: { active, revision } }] });
  write.mockResolvedValue(response({ status: "ok" }));
  await mount();
  await click(active ? "Pause practice sets" : "Assign practice sets");
  expect(write).toHaveBeenCalledTimes(1);
  const [url, , options] = write.mock.calls[0];
  expect(url).toBe("/api/admin/ranking/label/guess-ideas");
  expect(JSON.parse(String(options?.body))).toEqual({ active: !active, revision });
  expect(read).toHaveBeenCalledTimes(2);
});

test("a changed assignment needs fresh data and never claims success", async () => {
  const revision = "c".repeat(64);
  read.mockResolvedValue({ ...ownerData, helpers: [{ ...account, guess_ideas: { active: false, revision } }] });
  write.mockResolvedValue(response({}, 409));
  await mount();
  await click("Assign practice sets");
  expect(host.textContent).toContain("The assignment changed");
  expect(host.textContent).not.toContain("Practice sets assigned.");
  expect(write).toHaveBeenCalledTimes(1);
  expect(read).toHaveBeenCalledTimes(2);
});

test("older or malformed responses never offer assignment", async () => {
  read.mockResolvedValue({ ...ownerData, helpers: [account, { ...account, guess_ideas: { active: false, revision: "?" } }] });
  await mount();
  expect(host.textContent).not.toContain("Assign practice sets");
  expect(host.textContent).not.toContain("Pause practice sets");
});
