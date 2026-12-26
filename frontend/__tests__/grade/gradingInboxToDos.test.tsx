/** @jest-environment jsdom */

/**
 * The grading inbox opens on what there is to do: a total, the sets, one button in reach,
 * and how far each area is from the 200 grades it needs before a judge can be tested.
 * Every set and number here is made up.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { SWRConfig } from "swr";

import LabelPage from "@/app/grade/label/page";
import { areasToward, GRADES_NEEDED, SETS_THAT_COUNT, waitingLine } from "@/app/grade/label/towardChecks";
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

test("a finished inbox says so and does not make up a total", async () => {
  sets = [{ ...DRAFTS, completed_count: 50 }, DONE, GAME];
  discover = false;
  searches = { total: 200, graded: 200 };
  await open();
  expect(part("label-inbox-total")).toBeNull();
  expect(part("label-inbox-empty")?.textContent).toBe("You’re caught up. Extra grading is optional.");
});

// ── How far to go ───────────────────────────────────────────────────────────

test("shows how many grades each area still needs, and what to open for it", async () => {
  await open();
  const row = (key: string) => part(`label-toward-${key}`)?.textContent;
  expect(row("daily")).toBe("Daily cards164 of 20036 more to goGrade Game cards");
  expect(row("rodeo")).toBe("Rodeo cards58 of 200142 more to goGrade Rodeo cards in play");
  expect(row("searches")).toBe("searches72 of 200128 more to goGrade searches");
  expect(part("label-toward-searches")?.querySelector("a")?.getAttribute("href")).toBe("/grade/search");
  const bar = part("label-toward-daily")?.querySelector('[role="progressbar"]');
  expect([bar?.getAttribute("aria-valuenow"), bar?.getAttribute("aria-valuemax")]).toEqual(["164", "200"]);
  expect(part("label-nearest-check")?.textContent).toBe("36 more Daily cards until we can test automatic checks");
});

test("one tap opens a set that counts, even one folded away as optional", async () => {
  await open();
  await press("Grade Game cards", part("label-toward-daily")!);
  expect(opened()).toEqual(["/api/admin/ranking/label/batch/label-game-cards-v1"]);
});

test("a set with practice starts with its examples the first time", async () => {
  sets = [DRAFTS, { ...IN_PLAY, completed_count: 0, example_count: 1 }, GAME];
  await open();
  await press("Grade Rodeo cards in play", part("label-toward-rodeo")!);
  expect(text()).toContain("Start practice");
});

test("200 grades means a judge can be tested, and never that checks are on", async () => {
  counts.mockResolvedValue(grades(200, 215));
  await open();
  for (const [key, count] of [["daily", "200"], ["rodeo", "215"]]) {
    expect(part(`label-toward-${key}`)?.textContent).toContain(`${count} of 200Enough to test a judge`);
    expect(part(`label-toward-${key}`)?.querySelector("button, a")).toBeNull();
  }
  expect(part("label-nearest-check")?.textContent).toBe("128 more searches until we can test automatic checks");
  expect(part("label-toward-checks")?.textContent).not.toMatch(/\b(?:is|are|now|turned?) on\b/i);
});

test("a finished set of searches is enough only when every one of them can be scored", async () => {
  searches = { total: 200, graded: 200 };
  scored.mockResolvedValue(searchGrades(149, 50, 1));
  await open();
  const row = () => part("label-toward-searches")?.textContent;
  expect(row()).toBe(
    "searches199 of 2001 more to goNothing waiting for this now1 graded search can’t be scored, so it doesn’t count.",
  );
  await act(async () => root.unmount());
  root = createRoot(host);
  scored.mockResolvedValue(searchGrades(150, 50));
  await open();
  expect(row()).toBe("searches200 of 200Enough to test a judge");
});

test("before the first search is graded there is nothing to read", async () => {
  searches = { total: 200, graded: 0 };
  await open();
  expect(scored).not.toHaveBeenCalled();
  expect(part("label-toward-searches")?.textContent).toBe("searches0 of 200200 more to goGrade searches");
});

test("one grade to go reads as one", async () => {
  counts.mockResolvedValue(grades(199, 58));
  await open();
  expect(part("label-nearest-check")?.textContent).toBe("1 more Daily card until we can test automatic checks");
});

test("an area with no set waiting says so instead of offering a dead end", async () => {
  sets = [DRAFTS, IN_PLAY, { ...GAME, completed_count: 200 }];
  await open();
  expect(part("label-toward-daily")?.textContent).toContain("36 more to goNothing waiting for this now");
  expect(part("label-toward-daily")?.querySelector("button, a")).toBeNull();
  // Daily cards are nearer, but there are none to grade.
  expect(part("label-nearest-check")?.textContent).toBe("128 more searches until we can test automatic checks");
});

test.each([
  ["the read fails", () => counts.mockRejectedValueOnce(new Error("down"))],
  ["a count is missing", () => counts.mockResolvedValueOnce(grades(undefined, 58))],
  ["a count is not a count", () => counts.mockResolvedValueOnce(grades(164, -1))],
])("when %s it says so, shows no zero, and reads again only when asked", async (_, plan) => {
  plan();
  await open();
  expect(part("label-toward-checks-error")?.textContent).toContain("Couldn’t load your Daily and Rodeo counts.");
  expect(part("label-toward-daily")).toBeNull();
  expect(part("label-toward-checks")?.textContent).not.toContain("0 of 200");
  expect(part("label-toward-searches")).not.toBeNull();
  // Another area may be nearer, so the line at the top does not guess.
  expect(part("label-nearest-check")?.textContent).toBe("How close we are to automatic checks");
  await act(async () => { jest.advanceTimersByTime(30 * 60_000); });
  await act(async () => {
    window.dispatchEvent(new Event("focus"));
    window.dispatchEvent(new Event("online"));
    jest.advanceTimersByTime(60_000);
  });
  expect(counts).toHaveBeenCalledTimes(1);
  await press("Load counts again");
  await act(async () => { await Promise.resolve(); });
  expect(counts).toHaveBeenCalledTimes(2);
  expect(part("label-toward-daily")?.textContent).toContain("164 of 200");
  expect(part("label-toward-checks-error")).toBeNull();
});

test("when the search count fails, the inbox’s own count does not stand in for it, and only it is read again", async () => {
  searches = { total: 200, graded: 200 };
  scored.mockRejectedValueOnce(new Error("down"));
  await open();
  expect(part("label-toward-checks-error")?.textContent).toContain("Couldn’t load your search count.");
  expect(part("label-toward-searches")).toBeNull();
  expect(part("label-toward-daily")).not.toBeNull();
  await press("Load counts again");
  await act(async () => { await Promise.resolve(); });
  expect([counts.mock.calls.length, scored.mock.calls.length]).toEqual([1, 2]);
  expect(part("label-toward-searches")?.textContent).toContain("72 of 200");
});

test("when both reads fail it says so once, and one tap reads both again", async () => {
  counts.mockRejectedValueOnce(new Error("down"));
  scored.mockResolvedValueOnce(searchGrades(52, undefined));
  await open();
  expect(part("label-toward-checks-error")?.textContent).toContain("Couldn’t load your counts.");
  await press("Load counts again");
  await act(async () => { await Promise.resolve(); });
  expect(["daily", "rodeo", "searches"].map((key) => Boolean(part(`label-toward-${key}`)))).toEqual([true, true, true]);
});

test("the counts are read once a visit, with no timer behind them", async () => {
  await open();
  await act(async () => { jest.advanceTimersByTime(3 * 60 * 60_000); });
  expect([counts.mock.calls.length, scored.mock.calls.length]).toEqual([1, 1]);
});

test("the line at the top is there from the start, so the list does not move when the counts arrive", async () => {
  let arrive = (_: Awaited<ReturnType<typeof fetchEvalsLadderGrades>>) => {};
  counts.mockReturnValue(new Promise((done) => { arrive = done; }));
  await open();
  const line = part("label-nearest-check")!;
  expect(line.textContent).toBe("How close we are to automatic checks");
  expect(part("label-toward-checks")?.textContent).toContain("Loading your counts…");
  expect(part("label-toward-searches")).toBeNull();
  await act(async () => arrive(grades(164, 58)));
  expect(part("label-nearest-check")).toBe(line);
  expect(line.textContent).toBe("36 more Daily cards until we can test automatic checks");
});

// ── Who sees what ───────────────────────────────────────────────────────────

test("the owner has one tap to the friends page, and the inbox is marked as the page they are on", async () => {
  await open();
  const [inbox, friends] = Array.from(host.querySelectorAll('nav[aria-label="Grading pages"] a'));
  expect([inbox.textContent, inbox.getAttribute("href"), inbox.getAttribute("aria-current")]).toEqual(["Grading inbox", "/grade/label", "page"]);
  expect([friends.textContent, friends.getAttribute("href"), friends.getAttribute("aria-current")]).toEqual(["Friends & family", "/grade", null]);
});

test.each(["labeler", "admin"])("a %s sees their own list, and nothing that is the owner’s", async (level) => {
  mockSession.accessLevel = level;
  sets = [GAME, DONE];
  discover = null;
  await open();
  expect(part("label-inbox-total")?.textContent).toBe("12 to grade in 1 set.");
  expect(host.querySelector('nav[aria-label="Grading pages"]')).toBeNull();
  expect(part("label-toward-checks")).toBeNull();
  expect(part("label-nearest-check")).toBeNull();
  expect(counts).not.toHaveBeenCalled();
  expect(scored).not.toHaveBeenCalled();
});

// ── The same rules as /evals and the server ─────────────────────────────────

test("the bars and the sets are the ones /evals and the server use", () => {
  expect(GRADES_NEEDED).toBe(200);
  expect(LADDER_COPY.steps.humanGrades.metWhen).toContain("Two hundred graded items");
  expect(LADDER_COPY.steps.judgeAgreement.metWhen).toContain("eight of ten held-back items");
  // Both are listed in .github/ci-backend-to-frontend-tests.txt, so a server change runs this too.
  const ladder = readFileSync(resolve(__dirname, "../../../backend/app/routes/evals_ladder.py"), "utf8");
  const batch = readFileSync(resolve(__dirname, "../../../backend/app/utils/game_cards_label_batch.py"), "utf8");
  const game = /BATCH_GAME_CARDS_TRIAGE = "([^"]+)"/.exec(batch)![1];
  // Daily cards are graded in the game cards set only. Rodeo cards are in that set and in three of their own.
  expect(ladder).toMatch(/slate_id == BATCH_GAME_CARDS_TRIAGE,\s+or_\(\s+RankingGrade\.item_key\.like\("daily:%"\)/);
  expect(SETS_THAT_COUNT.daily).toEqual([game]);
  const own = /slate_id\.in_\(\s*\(([^)]*)\)/.exec(ladder)![1].match(/"[^"]+"/g)!.map((id) => id.slice(1, -1));
  expect([...SETS_THAT_COUNT.rodeo].sort()).toEqual([...own, game].sort());
  // With nothing known there is nothing to draw.
  expect(areasToward(null, null, [])).toEqual([]);
});
