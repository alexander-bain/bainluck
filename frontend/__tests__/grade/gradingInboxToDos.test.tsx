/** @jest-environment jsdom */

/**
 * The grading inbox opens on what there is to do: a total, the sets, one button in reach,
 * and how many grades each area still needs to have its 200.
 * Every set and number here is made up.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";

import LabelPage from "@/app/grade/label/page";
import { areasToward, GRADES_NEEDED, HELD_BACK_NEEDED, remainingLine, waitingLine } from "@/app/grade/label/towardChecksModel";
import { adminFetch, adminFetchJSON } from "@/lib/adminFetch";
import { fetchEvalsLadderGrades, fetchEvalsSearch } from "@/lib/api";
import { LADDER_COPY } from "@/lib/evals/copy";
import { loadWaitingAdminGradingRows } from "@/lib/ranking/otherGradingInbox373";

const mockSession = { mode: "account", accessLevel: "owner", displayName: "Sam", email: null, secret: "made-up", clearSecret: jest.fn() };
jest.mock("@/components/AuthProvider", () => ({ useOptionalAuthContext: () => ({ user: { uid: "sam" } }) }));
jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) => children,
  useAdminAuth: () => mockSession,
}));
jest.mock("@/hooks", () => ({ usePageTracking: jest.fn(), useScrollDepth: jest.fn(), useEngagementTime: jest.fn() }));
jest.mock("@/lib/discoverInteractions", () => ({ setDiscoverLearningGate: () => {} }));
jest.mock("@/lib/adminFetch", () => ({
  ...jest.requireActual("@/lib/adminFetch"), adminFetch: jest.fn(), adminFetchJSON: jest.fn(),
}));
jest.mock("@/lib/api", () => ({
  ...jest.requireActual("@/lib/api"), fetchEvalsLadderGrades: jest.fn(), fetchEvalsSearch: jest.fn(),
}));
jest.mock("@/lib/ranking/otherGradingInbox373", () => ({
  OTHER_GRADING_PROBE_TIMEOUT_MS: 2000,
  loadWaitingAdminGradingRows: jest.fn(),
}));

const read = jest.mocked(adminFetchJSON);
const counts = jest.mocked(fetchEvalsLadderGrades);
const scored = jest.mocked(fetchEvalsSearch);
const screens = jest.mocked(loadWaitingAdminGradingRows);

const set = (batch_id: string, title: string, total_items: number, completed_count: number, more = {}) => ({
  batch_id, title, short_label: title, intro: `${title}.`, surface: "label_triage", question_kind: "keep_fix_drop",
  used_for: "A made-up purpose.", example_count: 0, total_items, completed_count, ...more,
});
const DRAFTS = set("label-drafts-made-up", "Harbor cards", 50, 20);
const IN_PLAY = set("label-rodeo-in-play-v1", "Rodeo cards in play", 24, 15);
const GAME = set("label-game-cards-v1", "Game cards", 200, 188);
const DONE = set("label-rodeo-pair-v2", "Two ways", 20, 20);
const grades = (daily: unknown, rodeo: unknown) => ({
  daily_cards: { graded: daily, latest_at: null }, rodeo_cards: { graded: rodeo, latest_at: null }, groupings: { graded: 31, latest_at: null },
}) as Awaited<ReturnType<typeof fetchEvalsLadderGrades>>;
/** What /evals can score of 150 practice searches and 50 held back. */
const searchGrades = (practice: unknown, heldBack: unknown, excluded = 0) => ({
  as_of: "2024-02-01T00:00:00Z", practice: { searches: 150, graded: practice, excluded }, held_back: { searches: 50, graded: heldBack },
}) as Awaited<ReturnType<typeof fetchEvalsSearch>>;

let sets: ReturnType<typeof set>[];
let discover: boolean | null;
let searches: { total: number; graded: number } | null;
let host: HTMLElement;
let root: Root;

const text = () => host.textContent ?? "";
const part = (id: string) => host.querySelector<HTMLElement>(`[data-testid="${id}"]`);
const press = async (words: string, inside: ParentNode = host) => {
  const found = Array.from(inside.querySelectorAll("button")).find((b) => b.textContent?.includes(words));
  if (!found) throw new Error(`No button says ${words}`);
  await act(async () => found.click());
};
/** The addresses of sets this page has opened. */
const opened = () => read.mock.calls.map(([path]) => String(path)).filter((path) => path.includes("/label/batch/"));
async function open() {
  await act(async () => root.render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}><LabelPage /></SWRConfig>,
  ));
  await act(async () => { await Promise.resolve(); });
}

beforeAll(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  window.scrollTo = jest.fn();
});
beforeEach(() => {
  jest.useFakeTimers();
  mockSession.accessLevel = "owner";
  sets = [DRAFTS, IN_PLAY, GAME, DONE];
  discover = true;
  searches = { total: 200, graded: 72 };
  counts.mockReset().mockResolvedValue(grades(164, 58));
  scored.mockReset().mockResolvedValue(searchGrades(52, 20));
  screens.mockReset().mockResolvedValue({ rows: [], failedCount: 0 });
  jest.mocked(adminFetch).mockReset();
  read.mockReset().mockImplementation(async (path: string) => {
    if (path.includes("search-eval")) {
      if (!searches) throw new Error("not now");
      return { slate_id: "made-up", ...searches, items: [] };
    }
    if (path.includes("/label/batches")) {
      const ids = sets.map((s) => s.batch_id);
      const waiting = path.includes("waiting_links=searches");
      return {
        grader: "user:1", batches: sets,
        inbox_order: [...ids.slice(0, 2), ...(waiting ? ["searches"] : []), ...(discover === null ? [] : ["discover"]), ...ids.slice(2)]
          .map((id, i) => ({ id, place: i + 1, start_here: i === 0, record_only: false, ...(id === "discover" ? { title: "Discover cards", finished: !discover } : {}) })),
      };
    }
    if (path.includes("/label/batch/")) {
      const found = sets.find((s) => path.includes(s.batch_id))!;
      return { ...found, instructions: [], choices: [{ value: "keep", label: "Keep", hint: "Good." }], already_completed: found.completed_count,
        examples: found.example_count ? [{ item_key: "e1", kind: "keep_fix_drop", prompt: "Keep it?", choices: [{ value: "keep", label: "Keep", hint: "Good." }], card: { title: "A practice card", headline: null, category: "Local", date_line: "", outcomes: [], what_to_check: [] }, correct_answer: "keep", rule_tip: "Tip.", explanation: "Why." }] : [],
        items: [{ item_key: "c1", position: found.completed_count + 1, kind: "keep_fix_drop", prompt: "Keep it?", card: { title: "Will the ferry run late?", headline: null, category: "Local", date_line: "", outcomes: [], what_to_check: [] } }] };
    }
    throw new Error("Not part of this test");
  });
  window.localStorage.clear();
  host = document.body.appendChild(document.createElement("main"));
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  jest.useRealTimers();
});

// ── What is waiting ─────────────────────────────────────────────────────────

test("opens on what is waiting: the total, then the sets, then one button that says what it opens", async () => {
  await open();
  expect(host.querySelector("h1")?.textContent).toBe("What’s waiting for you");
  // 30 + 9 + 128. Optional and finished sets are not part of what is waiting.
  expect(part("label-inbox-total")?.textContent).toBe("167 to grade in 3 sets, plus a Discover round.");
  const page = host.innerHTML;
  const order = ["label-inbox-total", "label-inbox-waiting", "label-toward-checks", "your-progress-card"].map((id) => page.indexOf(id));
  expect(order).toEqual([...order].sort((a, b) => a - b));
  expect(order.every((at) => at > 0)).toBe(true);

  const main = () => Array.from(host.querySelectorAll("button")).find((b) => b.textContent?.startsWith("Continue"))?.textContent;
  expect(main()).toBe("Continue (30 left)Harbor cards");
  await press("Rodeo cards in play", part("label-inbox-waiting")!);
  expect(main()).toBe("Continue (9 left)Rodeo cards in play");
});

test("says at least when a list could not be checked, and gives no total when there is nothing to add up", async () => {
  screens.mockResolvedValue({ rows: [], failedCount: 1 });
  await open();
  expect(part("label-inbox-total")?.textContent).toBe("At least 167 to grade in 3 sets, plus a Discover round.");
  expect(waitingLine([], { discover: false, someUnchecked: false })).toBeNull();
  expect(waitingLine([], { discover: true, someUnchecked: false })).toBe("A Discover round.");
  expect(waitingLine([1], { discover: false, someUnchecked: false })).toBe("1 to grade in 1 set.");
  expect(waitingLine([1200, null], { discover: false, someUnchecked: false })).toBe("At least 1,200 to grade in 2 sets.");
});

test("says at least when the comparisons could not be restored", async () => {
  sets = [DRAFTS, set("label-fun-choice-v1", "Which would you guess?", 0, 0, { surface: "label_fun_choice", unavailable_reason: "held" })];
  await open();
  expect(part("comparison-unavailable")).not.toBeNull();
  expect(part("label-inbox-total")?.textContent).toBe("At least 158 to grade in 2 sets, plus a Discover round.");
});

test("a finished inbox says so and does not make up a total", async () => {
  sets = [{ ...DRAFTS, completed_count: 50 }, DONE, GAME];
  discover = false;
  searches = { total: 200, graded: 200 };
  await open();
  expect(part("label-inbox-total")).toBeNull();
  expect(part("label-inbox-empty")?.textContent).toBe("You’re caught up. Extra grading is optional.");
});

// ── How far to go ───────────────────────────────────────────────────────────

const NEUTRAL = "How close we are to automatic checks";
const line = () => part("label-remaining-line")?.textContent;
const row = (key: string) => part(`label-toward-${key}`)?.textContent;
const failure = () => part("label-toward-checks-error")?.textContent ?? null;
const again = async () => {
  await press("Load counts again");
  await act(async () => { await Promise.resolve(); });
};

test("shows how many grades every area still needs, and opens a set only where everything left in it is of that kind", async () => {
  await open();
  expect(line()).toBe("For automatic checks: 36 more Daily, 142 Rodeo, 128 searches");
  expect(row("daily")).toBe("Daily cards164 of 20036 more to go");
  expect(row("rodeo")).toBe("Rodeo cards58 of 200142 more to goGrade Rodeo cards in play");
  expect(row("searches")).toBe("Searches72 of 200128 more to goGrade searches");
  expect(part("label-toward-searches")?.querySelector("a")?.getAttribute("href")).toBe("/grade/search");
  // Game cards holds both kinds, so it is offered for neither, and says so.
  expect(row("mixed")).toBe("12 left in Game cards, Daily or RodeoOpen");
  const bar = part("label-toward-daily")?.querySelector('[role="progressbar"]');
  expect([bar?.getAttribute("aria-valuenow"), bar?.getAttribute("aria-valuemax")]).toEqual(["164", "200"]);
});

test("one tap opens a set, even one folded away as optional", async () => {
  await open();
  const button = part("label-toward-mixed")!.querySelector("button")!;
  expect(button.getAttribute("aria-label")).toBe("Open Game cards");
  await act(async () => button.click());
  expect(opened()).toEqual(["/api/admin/ranking/label/batch/label-game-cards-v1"]);
});

test("the owner skips forced practice and opens real cards directly, keeping the guide reachable", async () => {
  sets = [DRAFTS, { ...IN_PLAY, completed_count: 0, example_count: 1 }, GAME];
  await open();
  await press("Grade Rodeo cards in play", part("label-toward-rodeo")!);
  expect(text()).not.toContain("Start practice");
  expect(text()).toContain("Card 1 of 1");
  expect(text()).toContain("How to answer");
});

test("one Rodeo card short with only Game cards open: it never says that a Rodeo card is waiting there", async () => {
  sets = [{ ...GAME, total_items: 202, completed_count: 200 }];
  counts.mockResolvedValue(grades(180, 199));
  await open();
  expect(row("rodeo")).toBe("Rodeo cards199 of 2001 more to go");
  expect(part("label-toward-rodeo")?.querySelector("button, a")).toBeNull();
  expect(row("mixed")).toBe("2 left in Game cards, Daily or RodeoOpen");
  expect(line()).toBe("For automatic checks: 20 more Daily, 1 Rodeo, 128 searches");
});

test("with nothing left to grade in an area it shows the number and offers nothing", async () => {
  sets = [DRAFTS, { ...GAME, completed_count: 200 }];
  await open();
  expect(row("rodeo")).toBe("Rodeo cards58 of 200142 more to go");
  expect(part("label-toward-mixed")).toBeNull();
  expect(part("label-toward-checks")?.querySelectorAll("button")).toHaveLength(0);
});

/** Words that would say an area is ready, or that something is running. No source here can show either. */
const READY = /\b(?:enough|ready|met|done|complete|can (?:be tested|test|start)|(?:is|are|now|turns?|turned) on)\b/i;

test("200 card grades are 200 grades: it never says that a judge can start, because the count shows no reserve", async () => {
  counts.mockResolvedValue(grades(200, 1431));
  await open();
  for (const [key, count] of [["daily", "200"], ["rodeo", "1,431"]]) {
    expect(row(key)).toContain(`${count} gradedHas its 200 grades`);
    expect(part(`label-toward-${key}`)?.querySelector("button, a")).toBeNull();
  }
  expect(line()).toBe("For automatic checks: 128 more searches");
  const section = part("label-toward-checks")!.textContent!;
  expect(section).toContain("needs 200 grades in an area, 50 of them held back to test it");
  expect(section).toContain("The card counts do not show how many are held back.");
  expect(section).not.toMatch(READY);
});

test("with 200 in every area and 48 searches held back, it gives the 48 and the 50, and calls nothing ready", async () => {
  searches = { total: 200, graded: 200 };
  scored.mockResolvedValue(searchGrades(152, 48));
  counts.mockResolvedValue(grades(200, 200));
  await open();
  expect(line()).toBe("Daily, Rodeo and searches all have 200 grades");
  expect(row("searches")).toBe("Searches200 gradedHas its 200 grades48 of them are held back, and a judge needs 50.");
  expect(`${line()} ${part("label-toward-checks")!.textContent}`).not.toMatch(READY);
});

test("a finished set of searches is enough only when every one of them can be scored", async () => {
  searches = { total: 200, graded: 200 };
  scored.mockResolvedValue(searchGrades(149, 50, 1));
  await open();
  expect(row("searches")).toBe("Searches199 of 2001 more to go1 graded search can’t be scored, so it doesn’t count.");
  expect(line()).toBe("For automatic checks: 36 more Daily, 142 Rodeo, 1 search");
  await act(async () => root.unmount());
  root = createRoot(host);
  scored.mockResolvedValue(searchGrades(150, 50));
  counts.mockResolvedValue(grades(200, 200));
  await open();
  expect(row("searches")).toBe("Searches200 gradedHas its 200 grades50 of them are held back.");
  expect(line()).toBe("Daily, Rodeo and searches all have 200 grades");
});

test.each([
  ["one held-back search", searchGrades(150, 50)],
  ["one of them, with three more that can’t be scored", searchGrades(147, 50, 3)],
])("while the set wants %s graded again, its count gives no number, and a new grade settles it", async (_, count) => {
  sets = [DONE];
  discover = null;
  counts.mockResolvedValue(grades(200, 200));
  searches = { total: 200, graded: 199 };
  scored.mockResolvedValue(count);
  await open();
  expect(part("label-inbox-total")?.textContent).toBe("1 to grade in 1 set.");
  expect(row("searches")).toBe("Searches1 left to gradeGrade searches");
  expect(part("label-toward-searches")?.querySelector('[role="progressbar"]')).toBeNull();
  expect(row("rodeo")).toContain("Has its 200 grades");
  expect(line()).toBe(NEUTRAL);
  await act(async () => root.unmount());
  root = createRoot(host);
  searches = { total: 200, graded: 200 };
  scored.mockResolvedValue(searchGrades(150, 50));
  await open();
  expect(line()).toBe("Daily, Rodeo and searches all have 200 grades");
});

test("with nothing left to open in such a set it says that there is no count, and offers nothing", async () => {
  searches = { total: 200, graded: 199 };
  const answer = read.getMockImplementation()!;
  // The one that is due has no wording, so it cannot be graded yet.
  read.mockImplementation(async (...ask) => !ask[0].includes("search-eval") ? answer(...ask)
    : { ...(await answer(...ask) as object), items: [{ item_key: "s1", query: " ", cards: [] }] });
  scored.mockResolvedValue(searchGrades(150, 50));
  await open();
  expect(row("searches")).toBe("SearchesNo count right now");
  expect(part("label-toward-searches")?.querySelector("a, button")).toBeNull();
  expect(line()).toBe(NEUTRAL);
});

test("a count that is a few minutes behind the set still gives its own number", async () => {
  searches = { total: 200, graded: 200 };
  scored.mockResolvedValue(searchGrades(146, 50, 1));
  await open();
  expect(row("searches")).toContain("196 of 2004 more to go");
});

test("without a set of searches the top line does not speak for every area", async () => {
  searches = { total: 0, graded: 0 };
  counts.mockResolvedValue(grades(200, 200));
  await open();
  expect(row("searches")).toBeUndefined();
  expect(failure()).toBeNull();
  expect(line()).toBe(NEUTRAL);
});

test("before the first search is graded there is nothing to read", async () => {
  searches = { total: 200, graded: 0 };
  await open();
  expect(scored).not.toHaveBeenCalled();
  expect(row("searches")).toBe("Searches0 of 200200 more to goGrade searches");
});

test("the counts are everybody’s who can grade as an admin, so the page never calls them yours", async () => {
  await open();
  const section = part("label-toward-checks")!.textContent!;
  expect(section).toContain("graded by you or another admin");
  expect(section).not.toMatch(/your grades|with you\b|you (?:need|have)/i);
  expect(line()).not.toMatch(/\byou/i);
});

test("a list that did not load keeps the top line neutral, however close another area is", async () => {
  searches = null;
  await open();
  expect(line()).toBe(NEUTRAL);
  expect(row("daily")).toContain("36 more to go");
  searches = { total: 200, graded: 200 };
  scored.mockResolvedValue(searchGrades(149, 50, 1));
  await press("Try again");
  await act(async () => { await Promise.resolve(); });
  expect(line()).toBe("For automatic checks: 36 more Daily, 142 Rodeo, 1 search");
});

test.each(["never answers", "fails"])("when the list of searches %s on a second try, the count from the first one is gone", async (how) => {
  sets = [DONE];
  discover = null;
  searches = { total: 200, graded: 199 };
  screens.mockResolvedValueOnce({ rows: [], failedCount: 1 });
  await open();
  expect(part("label-inbox-total")?.textContent).toBe("At least 1 to grade in 1 set.");
  const answer = read.getMockImplementation()!;
  read.mockImplementation((...ask) => !ask[0].includes("search-eval") ? answer(...ask)
    : how === "fails" ? Promise.reject(new Error("down")) : new Promise(() => {}));
  await press("Try again");
  await act(async () => { jest.advanceTimersByTime(2_500); });
  await act(async () => { await Promise.resolve(); });
  expect(part("label-inbox-probe-error")?.textContent).toContain("Couldn't check 1 other grading screen right now.");
  expect(part("label-inbox-total")).toBeNull();
  expect(row("searches")).toBeUndefined();
  expect(text()).not.toContain("Grade searches");
  expect(line()).toBe(NEUTRAL);
});

test("after a second try finds more work, it waits for the list that has it before it says what is waiting", async () => {
  sets = [DONE];
  discover = null;
  searches = null;
  await open();
  expect(part("label-inbox-probe-error")).not.toBeNull();
  searches = { total: 200, graded: 199 };
  const answer = read.getMockImplementation()!;
  let arrive = () => {};
  read.mockImplementation(async (...ask) => {
    if (ask[0].includes("/label/batches")) await new Promise<void>((done) => { arrive = done; });
    return answer(...ask);
  });
  await press("Try again");
  await act(async () => { jest.advanceTimersByTime(4_000); });
  expect(text()).toContain("Loading labeling set…");
  expect(text()).not.toContain("Nothing waiting right now");
  expect(part("label-toward-checks")).toBeNull();
  await act(async () => arrive());
  expect(part("label-inbox-total")?.textContent).toBe("1 to grade in 1 set.");
  expect(part("label-inbox-empty")).toBeNull();
  expect(row("searches")).toContain("Grade searches");
});

test("if that list fails, it says so instead of loading for ever", async () => {
  searches = null;
  await open();
  searches = { total: 200, graded: 199 };
  const answer = read.getMockImplementation()!;
  read.mockImplementation((...ask) => ask[0].includes("/label/batches") ? Promise.reject(new Error("down")) : answer(...ask));
  await press("Try again");
  await act(async () => { await Promise.resolve(); });
  expect(part("label-inbox-error")).not.toBeNull();
  expect(part("label-inbox-waiting")?.textContent).toContain("Harbor cards");
  expect(part("label-inbox-total")).toBeNull();
});

test("when the sets fail to load again, the last ones stay in the list but are not added up", async () => {
  screens.mockResolvedValueOnce({ rows: [], failedCount: 1 });
  await open();
  expect(row("mixed")).toContain("12 left");
  const answer = read.getMockImplementation()!;
  read.mockImplementation((...ask) => ask[0].includes("/label/batches") ? Promise.reject(new Error("down")) : answer(...ask));
  await press("Try again");
  await act(async () => { await Promise.resolve(); });
  expect(part("label-inbox-error")).not.toBeNull();
  expect(part("label-inbox-waiting")?.textContent).toContain("Harbor cards");
  expect(part("label-inbox-total")).toBeNull();
  expect(row("mixed")).toBeUndefined();
  expect(part("label-toward-rodeo")?.querySelector("button")).toBeNull();
  expect(line()).toBe(NEUTRAL);
});

test.each([
  ["the read fails", () => counts.mockRejectedValueOnce(new Error("down"))],
  ["a count is missing", () => counts.mockResolvedValueOnce(grades(undefined, 58))],
  ["a count is not a count", () => counts.mockResolvedValueOnce(grades(164, -1))],
])("when %s it says so, shows no zero, and reads again only when asked", async (_, plan) => {
  plan();
  await open();
  expect(failure()).toContain("Couldn’t load the Daily and Rodeo counts.");
  expect(part("label-toward-daily")).toBeNull();
  expect(part("label-toward-checks")?.textContent).not.toContain("0 of 200");
  expect(part("label-toward-searches")).not.toBeNull();
  expect(line()).toBe(NEUTRAL);
  await act(async () => { jest.advanceTimersByTime(30 * 60_000); });
  await act(async () => {
    window.dispatchEvent(new Event("focus"));
    window.dispatchEvent(new Event("online"));
    jest.advanceTimersByTime(60_000);
  });
  expect(counts).toHaveBeenCalledTimes(1);
  await again();
  expect([counts.mock.calls.length, scored.mock.calls.length]).toEqual([2, 1]);
  expect(row("daily")).toContain("164 of 200");
  expect(failure()).toBeNull();
});

test("when the search count fails, the inbox’s own count does not stand in for it, and only it is read again", async () => {
  searches = { total: 200, graded: 200 };
  scored.mockRejectedValueOnce(new Error("down"));
  await open();
  expect(failure()).toContain("Couldn’t load the search count.");
  expect(part("label-toward-searches")).toBeNull();
  expect(part("label-toward-daily")).not.toBeNull();
  await again();
  expect([counts.mock.calls.length, scored.mock.calls.length]).toEqual([1, 2]);
  expect(row("searches")).toContain("72 of 200");
});

test("when both reads fail it says so once, and one tap reads both again", async () => {
  counts.mockRejectedValueOnce(new Error("down"));
  scored.mockResolvedValueOnce(searchGrades(52, undefined));
  await open();
  expect(failure()).toContain("Couldn’t load the counts.");
  await again();
  expect(["daily", "rodeo", "searches"].map((key) => Boolean(row(key)))).toEqual([true, true, true]);
});

test("a second visit whose reads fail does not show the first visit’s counts", async () => {
  const kept = new Map();
  const visit = async () => {
    await act(async () => root.unmount());
    await act(async () => { jest.advanceTimersByTime(5 * 60_000); });
    root = createRoot(host);
    await act(async () => root.render(<SWRConfig value={{ provider: () => kept }}><LabelPage /></SWRConfig>));
    await act(async () => { jest.advanceTimersByTime(50); });
  };
  searches = { total: 200, graded: 199 };
  scored.mockResolvedValue(searchGrades(149, 50));
  await visit();
  expect(row("searches")).toContain("199 of 200");
  searches = { total: 200, graded: 200 };
  counts.mockRejectedValueOnce(new Error("down"));
  scored.mockRejectedValueOnce(new Error("down"));
  await visit();
  expect([counts.mock.calls.length, scored.mock.calls.length]).toEqual([2, 2]);
  expect(failure()).toContain("Couldn’t load the counts.");
  expect(["daily", "rodeo", "searches"].map((key) => Boolean(row(key)))).toEqual([false, false, false]);
  expect(line()).toBe(NEUTRAL);
  scored.mockResolvedValue(searchGrades(150, 50));
  await again();
  expect(row("searches")).toContain("200 graded");
  expect(failure()).toBeNull();
});

test("the counts are read once a visit, with no timer behind them", async () => {
  await open();
  await act(async () => { jest.advanceTimersByTime(3 * 60 * 60_000); });
  expect([counts.mock.calls.length, scored.mock.calls.length]).toEqual([1, 1]);
});

test("going into a set and back is a new visit, and shows nothing old while it reads", async () => {
  sets = [DRAFTS, { ...IN_PLAY, completed_count: 0, example_count: 1 }, GAME];
  await open();
  await press("Grade Rodeo cards in play", part("label-toward-rodeo")!);
  expect(part("label-toward-checks")).toBeNull();
  let arrive = (_: Awaited<ReturnType<typeof fetchEvalsLadderGrades>>) => {};
  counts.mockReturnValue(new Promise((done) => { arrive = done; }));
  await press("Back to inbox");
  expect(line()).toBe(NEUTRAL);
  expect(part("label-toward-checks")?.textContent).toContain("Loading the counts…");
  expect(row("rodeo")).toBeUndefined();
  await act(async () => arrive(grades(164, 59)));
  expect(row("rodeo")).toContain("59 of 200");
  expect([counts.mock.calls.length, scored.mock.calls.length]).toEqual([2, 2]);
});

test("the line at the top is there from the start, so the list does not move when the counts arrive", async () => {
  let arrive = (_: Awaited<ReturnType<typeof fetchEvalsLadderGrades>>) => {};
  counts.mockReturnValue(new Promise((done) => { arrive = done; }));
  await open();
  const top = part("label-remaining-line")!;
  expect(line()).toBe(NEUTRAL);
  expect(part("label-toward-checks")?.textContent).toContain("Loading the counts…");
  expect(part("label-toward-searches")).toBeNull();
  await act(async () => arrive(grades(164, 58)));
  expect(part("label-remaining-line")).toBe(top);
  expect(line()).toBe("For automatic checks: 36 more Daily, 142 Rodeo, 128 searches");
});

// ── Who sees what ───────────────────────────────────────────────────────────

test("the owner has one tap to the helper daily round, and the inbox is marked as the page they are on", async () => {
  await open();
  const [inbox, friends] = Array.from(host.querySelectorAll('nav[aria-label="Grading pages"] a'));
  expect([inbox.textContent, inbox.getAttribute("href"), inbox.getAttribute("aria-current")]).toEqual(["Owner inbox", "/grade/label", "page"]);
  expect([friends.textContent, friends.getAttribute("href"), friends.getAttribute("aria-current")]).toEqual(["Helper daily round", "/grade", null]);
  expect(host.querySelector('[data-testid="label-inbox-needs-you-heading"]')?.textContent).toBe("Needs you now");
});

test("server optional flags partition Needs you now vs collapsed Optional for the owner", async () => {
  const customRequired = { ...DRAFTS, batch_id: "label-drafts-req", title: "Ship check set" };
  const customOptional = { ...DRAFTS, batch_id: "label-drafts-backlog", title: "Standing backlog" };
  sets = [customRequired, customOptional];
  read.mockImplementation(async (path: string) => {
    if (path.includes("/label/batches")) {
      return {
        batches: [
          { ...customRequired, optional: false, start_here: true, place: 1 },
          { ...customOptional, optional: true, start_here: false, place: 2 },
        ],
        inbox_order: [
          { id: customRequired.batch_id, place: 1, start_here: true, record_only: false, optional: false },
          { id: customOptional.batch_id, place: 2, start_here: false, record_only: false, optional: true },
        ],
      };
    }
    return { batch_id: customRequired.batch_id, total_items: 4, already_completed: 0, items: [], examples: [] };
  });
  await open();
  expect(part("label-inbox-waiting")?.textContent).toContain("Ship check set");
  expect(part("label-inbox-waiting")?.textContent).not.toContain("Standing backlog");
  const optional = part("label-inbox-optional") as HTMLDetailsElement | null;
  expect(optional).not.toBeNull();
  expect(optional?.open).toBe(false);
  expect(optional?.querySelector("summary")?.textContent).toBe("Optional (1)");
  expect(optional?.textContent).toContain("Standing backlog");
});

test.each(["labeler", "admin"])("a %s sees their own list, and nothing that is the owner’s", async (level) => {
  mockSession.accessLevel = level;
  sets = [GAME, DONE];
  discover = null;
  await open();
  expect(part("label-inbox-total")?.textContent).toBe("12 to grade in 1 set.");
  expect(host.querySelector('nav[aria-label="Grading pages"]')).toBeNull();
  expect(part("label-toward-checks")).toBeNull();
  expect(part("label-remaining-line")).toBeNull();
  expect(counts).not.toHaveBeenCalled();
  expect(scored).not.toHaveBeenCalled();
});

// ── The same rules as /evals ────────────────────────────────────────────────

test("the bars are the ones /evals gives, and it speaks for the three areas together or not at all", () => {
  expect([GRADES_NEEDED, HELD_BACK_NEEDED]).toEqual([200, 50]);
  expect(LADDER_COPY.steps.humanGrades.metWhen).toContain("Two hundred graded items for the area, fifty of them held back");
  expect(LADDER_COPY.steps.judgeAgreement.metWhen).toContain("eight of ten held-back items");
  // With nothing known there is nothing to draw.
  expect(areasToward(null, null, [])).toEqual([]);
  const all = { count: { graded: 200, heldBack: 50, unscored: 0 }, set: { graded: 200, left: 0 } };
  expect(remainingLine(areasToward({ daily: 88, rodeo: 1431 }, all, []))).toBe("For automatic checks: 112 more Daily cards");
  expect(remainingLine(areasToward({ daily: 200, rodeo: 150 }, all, []))).toBe("For automatic checks: 50 more Rodeo cards");
  expect(remainingLine(areasToward({ daily: 200, rodeo: 200 }, null, []))).toBeNull();
});
