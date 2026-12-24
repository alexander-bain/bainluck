/** @jest-environment jsdom */
/**
 * Merging 22 admin pages into six must not lose anything Alex could DO there
 * (#16556). Each test starts from the OLD address, follows its forward, opens the
 * real page and presses the real button, then checks what was sent.
 *
 * The second half of the promise: a screen may only say something happened once
 * the server has said so. Undo used to redraw first and ask afterwards. Nor may it
 * say that nothing happened, unless the server refused: an answer can get lost after
 * the thing was done.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";

let mockAddress = new URL("https://www.bainluck.com/admin");
let mockMode: "secret" | "account" = "secret";

jest.mock("next/navigation", () => ({
  usePathname: () => mockAddress.pathname,
  useSearchParams: () => mockAddress.searchParams,
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), prefetch: jest.fn() }),
}));
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children, scroll: _scroll, prefetch: _prefetch, ...rest }: Record<string, unknown>) =>
    require("react").createElement("a", { href, ...rest }, children),
}));
jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));
jest.mock("@/lib/analytics", () => ({ trackEvent: jest.fn() }));
const mockAuth = { secret: "typed-secret", email: null, accessLevel: "owner", clearSecret: jest.fn() };
jest.mock("@/components/admin/AdminAuthProvider", () => ({
  useAdminAuth: () => ({ ...mockAuth, mode: mockMode }),
}));

import ContentQualityPage from "@/app/admin/discover-quality/page";
import DataMatchingPage from "@/app/admin/matching/page";
import { newAdminAddress } from "@/lib/adminSections";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

interface Sent {
  method: string;
  path: string;
  params: Record<string, string>;
  body: Record<string, unknown> | null;
  headers: Record<string, string>;
}
/** "lost": the server did it, and the connection dropped before its answer got back. */
type Answer = { status?: number; json: unknown } | "lost";

let sent: Sent[] = [];
let answers: Record<string, Answer | ((s: Sent) => Answer)> = {};
let host: HTMLDivElement;
let root: Root;

const writes = () => sent.filter((s) => s.method !== "GET");
const text = () => host.textContent ?? "";

/** Requests, dynamic imports and SWR each take a few turns of the event loop. */
const settle = async () => {
  for (let i = 0; i < 6; i += 1) await act(async () => new Promise((r) => setTimeout(r, 0)));
};

function button(name: string | RegExp, within: ParentNode = host): HTMLButtonElement {
  const found = Array.from(within.querySelectorAll("button")).find((b) =>
    typeof name === "string" ? b.textContent?.trim() === name : name.test(b.textContent ?? ""),
  );
  if (!found) throw new Error(`No button ${name}. On screen: ${text().slice(0, 600)}`);
  return found;
}
const press = async (name: string | RegExp, within?: ParentNode) => {
  await act(async () => button(name, within).click());
  await settle();
};

/** Follow the old address and open the page it lands on. */
async function openOld(name: string) {
  mockAddress = new URL(newAdminAddress(name) as string, "https://www.bainluck.com");
  await openHere();
}
async function openHere() {
  const Page = mockAddress.pathname === "/admin/matching" ? DataMatchingPage : ContentQualityPage;
  await act(async () =>
    root.render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
        <Page />
      </SWRConfig>,
    ),
  );
  await settle();
}

beforeEach(() => {
  sent = [];
  answers = {};
  mockMode = "secret";
  window.sessionStorage.clear();
  window.prompt = jest.fn(() => "second-token");
  global.fetch = jest.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = new URL(String(input));
    const call: Sent = {
      method: init.method ?? "GET",
      path: url.pathname,
      params: Object.fromEntries(url.searchParams),
      body: typeof init.body === "string" ? JSON.parse(init.body) : null,
      headers: (init.headers ?? {}) as Record<string, string>,
    };
    sent.push(call);
    const planned = answers[`${call.method} ${call.path}`];
    const answer = typeof planned === "function" ? planned(call) : (planned ?? { status: 404, json: { detail: "Not planned" } });
    if (answer === "lost") throw new TypeError("Failed to fetch");
    const { status = 200, json } = answer;
    return { ok: status < 400, status, json: async () => json, text: async () => JSON.stringify(json) } as Response;
  }) as typeof fetch;
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

const REFUSED: Answer = { status: 403, json: { detail: "This destructive operation needs the typed secret" } };
/** Neither says whether the thing was done. */
const UNCLEAR: [string, Answer][] = [
  ["the answer was lost", "lost"],
  ["the server broke down", { status: 500, json: { detail: "boom" } }],
];
const saysItIsUnclear = () => {
  expect(text()).toContain("No clear answer from the server, so this may have gone through. Reload the page to see.");
  expect(text()).not.toMatch(/nothing changed|not saved|not started|not added/i);
};

describe("1. boost or demote (was /admin/feed-review)", () => {
  const feed = (id: number): Answer => ({
    json: {
      items: [
        { type: "futures", score: 71, reason: "", headline: "", data: { id, name: "A made-up market", source: "kalshi" } },
        { type: "event", score: 64, reason: "", headline: "", data: { id, home_team: "Harbor", away_team: "Summit" } },
      ],
    },
  });

  it("sends the signal with the note that was typed, for that one card", async () => {
    answers = {
      "GET /api/feed": feed(9001),
      "POST /api/admin/ranking-judgments/curation-signal": { json: { ok: true } },
    };
    await openOld("feed-review");
    const [market, game] = Array.from(host.querySelectorAll("li"));
    const note = market.querySelector("input") as HTMLInputElement;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(note, "Too obscure");
      note.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await press("Demote", market);

    expect(writes()).toHaveLength(1);
    expect(writes()[0]).toMatchObject({
      path: "/api/admin/ranking-judgments/curation-signal",
      body: { url: "bainluck://futures/9001", signal: "demote", notes: "[A made-up market] Too obscure" },
      headers: { Authorization: "Bearer typed-secret" },
    });
    expect(market.textContent).toContain("Demoted");
    // The game shares the market's number and is a different card.
    expect(game.textContent).not.toContain("Demoted");
    await press("Boost", game);
    expect(writes()[1].body).toMatchObject({ url: "bainluck://event/9001", signal: "boost" });
  });

  it("does not claim it was sent when the server said no", async () => {
    answers = {
      "GET /api/feed": feed(9002),
      "POST /api/admin/ranking-judgments/curation-signal": { status: 500, json: { detail: "boom" } },
    };
    await openOld("feed-review");
    await press("Boost", host.querySelector("li") as HTMLElement);
    expect(text()).toContain("Not sent.");
    expect(text()).not.toContain("Boosted");
  });
});

describe("2. undo a proposed change (was /admin/label-pass)", () => {
  const pending: Answer = {
    json: {
      items: [
        { id: 11, item_name: "First made-up card", decision: "llm_proposed_promote", category: "politics", features: {} },
        { id: 12, item_name: "Second made-up card", decision: "llm_proposed_downrank", category: "weather", features: {} },
      ],
    },
  };
  const plan = (undo: Answer) => ({
    "GET /api/admin/label-pass/pending": pending,
    "POST /api/admin/label-pass/verdict": { json: { new_id: 501, applied: true } },
    "POST /api/admin/label-pass/undo": undo,
  });

  it("asks for the second token, removes the saved answer, and brings the card back", async () => {
    answers = plan({ json: { ok: true } });
    await openOld("label-pass");
    await press(/^Accept/);
    expect(text()).toContain("Second made-up card");

    await press(/^Undo last/);
    expect(window.prompt).toHaveBeenCalledTimes(1);
    expect(writes()[1]).toMatchObject({
      path: "/api/admin/label-pass/undo",
      body: { decision_id: 501 },
      headers: { "X-Admin-Destructive-Token": "second-token" },
    });
    expect(text()).toContain("First made-up card");
  });

  it("changes nothing on screen when the server refuses, or the token is not entered", async () => {
    answers = plan(REFUSED);
    await openOld("label-pass");
    await press(/^Accept/);
    await press(/^Undo last/);
    expect(text()).toContain("Second made-up card");
    expect(text()).toContain("The server refused it, so nothing changed.");

    (window.prompt as jest.Mock).mockReturnValue(null);
    await press(/^Undo last/);
    expect(text()).toContain("The second token was not entered, so nothing changed.");
    expect(writes().filter((w) => w.path.endsWith("/undo"))).toHaveLength(1);
  });

  it.each(UNCLEAR)("does not say the undo failed when %s", async (_why, answer) => {
    answers = plan(answer);
    await openOld("label-pass");
    await press(/^Accept/);
    await press(/^Undo last/);
    saysItIsUnclear();
  });

  it("says so up front when signed in with an account, which the server always refuses", async () => {
    mockMode = "account";
    answers = plan({ json: { ok: true } });
    await openOld("label-pass");
    await press(/^Accept/);
    expect(button(/^Undo last/).disabled).toBe(true);
    expect(text()).toContain("Undo needs the admin secret.");
  });
});

describe("3. merge two teams, and undo (was /admin/team-clusters)", () => {
  const team = (id: number, name: string) => ({ id, name, slug: name.toLowerCase(), recent_events: 3, total_events: 9, mappings: 1 });
  const cluster = (key: string, a: string, b: string, first: number) => ({
    cluster_key: key,
    sport_key: "baseball_mlb",
    espn_id: null,
    status: "ambiguous",
    reason: "",
    members: [team(first, a), team(first + 1, b)],
    member_ids: [first, first + 1],
    recommended: { action: "merge", canonical_id: first, fold_ids: [first + 1], reason: "Same city." },
  });
  const plan = (verdict: Answer = { json: { ok: true } }, undo: Answer = { json: { ok: true } }) => ({
    "GET /api/admin/team-clusters/pending": {
      json: { items: [cluster("k1", "Harbor", "Harbor FC", 71), cluster("k2", "Summit", "Summit FC", 81)] },
    },
    "POST /api/admin/team-clusters/verdict": verdict,
    "POST /api/admin/team-clusters/undo": undo,
  });
  const key = async (k: string, repeat = false) => {
    await act(async () => window.dispatchEvent(new KeyboardEvent("keydown", { key: k, repeat })));
    await settle();
  };

  it("asks before it merges, names both teams, and sends the row that was picked to keep", async () => {
    answers = plan();
    await openOld("team-clusters");
    await press(/Harbor FC/); // keep the second row, not the suggested one
    await press(/^Same team: merge/);
    expect(writes()).toHaveLength(0);
    expect(host.querySelector('[role="alertdialog"]')?.textContent).toContain("Merge Harbor into Harbor FC (id 72)?");

    await press(/^Yes, merge/);
    expect(writes()).toHaveLength(1);
    expect(writes()[0]).toMatchObject({
      path: "/api/admin/team-clusters/verdict",
      body: { cluster_key: "k1", verdict: "merge", canonical_id: 72, fold_ids: [71], member_ids: [71, 72] },
      headers: { "X-Admin-Destructive-Token": "second-token" },
    });
    expect(text()).toContain("Summit FC");
  });

  it("cannot be merged by holding a key down, and can be cancelled", async () => {
    answers = plan();
    await openOld("team-clusters");
    await key("m");
    await key("m", true);
    await key("m", true);
    expect(writes()).toHaveLength(0);
    await press(/^Cancel/);
    expect(host.querySelector('[role="alertdialog"]')).toBeNull();
    await key("m");
    await key("m"); // a second press is a real yes
    expect(writes()).toHaveLength(1);
  });

  it("undoes a keep-apart answer, and is honest that a merge stays merged", async () => {
    answers = plan();
    await openOld("team-clusters");
    await press(/^Different teams/);
    expect(text()).toContain("Summit FC");
    await press(/^Undo last/);
    expect(writes()[1]).toMatchObject({ path: "/api/admin/team-clusters/undo", body: { cluster_key: "k1" } });
    expect(text()).toContain("Harbor FC");

    await press(/^Same team: merge/);
    await press(/^Yes, merge/);
    await press(/^Undo last/);
    expect(text()).toContain("The teams stay merged");
    expect(text()).toContain("Summit FC");
  });

  it("puts the pair back when the server refuses the answer", async () => {
    answers = plan(REFUSED);
    await openOld("team-clusters");
    await press(/^Different teams/);
    expect(text()).toContain("Harbor FC");
    expect(text()).toContain("The server refused it, so nothing changed.");
  });

  it.each(UNCLEAR)("does not say that nothing changed when %s: the merge may have been done", async (_why, answer) => {
    answers = plan(answer);
    await openOld("team-clusters");
    await press(/^Same team: merge/);
    await press(/^Yes, merge/);
    expect(writes()).toHaveLength(1);
    saysItIsUnclear();
  });

  it("does not offer it to an account session, which the server always refuses", async () => {
    mockMode = "account";
    answers = plan();
    await openOld("team-clusters");
    for (const name of [/^Same team/, /^Different teams/, /^Decide later/]) expect(button(name).disabled).toBe(true);
    expect(text()).toContain("Saving a decision here needs the admin secret.");
    await key("k");
    expect(writes()).toHaveLength(0);
  });
});

describe("4. fix a playoff match by hand (was /admin/eval)", () => {
  const grid: Answer = {
    json: {
      name: "NBA",
      columns: [{ key: "champion", label: "Wins it all" }],
      teams: [
        {
          name: "Harbor",
          cells: {
            champion: {
              merged_probability: 0.4,
              sources: [
                { source: "kalshi", probability: 0.2, market_name: "Champion 2027" },
                { source: "polymarket", probability: 0.6, market_name: "Champion 2027" },
              ],
            },
          },
        },
      ],
    },
  };
  const LIST = "/api/admin/matching-review/nba";
  const plan = (override: Answer = { json: { ok: true } }) => ({
    "GET /api/playoffs/nba": grid,
    "GET /api/admin/eval/decisions": { json: { decisions: [] } },
    "POST /api/admin/eval/decision": { json: { ok: true } },
    [`GET ${LIST}`]: {
      json: { overrides: [{ id: 5, type: "dismiss", source_name: "Summit:champion", decision: "rejected", context: null }] },
    },
    [`POST ${LIST}/override`]: override,
    [`DELETE ${LIST}/override/5`]: { json: { ok: true } },
  });

  it("saves the answer and adds it to the league's list", async () => {
    answers = plan();
    await openOld("eval");
    expect(text()).toContain("40 points apart");
    await press("Bad match");
    expect(writes().map((w) => [w.method, w.path])).toEqual([
      ["POST", "/api/admin/eval/decision"],
      ["POST", `${LIST}/override`],
    ]);
    expect(writes()[0].params).toMatchObject({ source_name: "nba:Harbor:champion", decision: "wrong", category: "grid" });
    expect(writes()[1].params).toMatchObject({ source_name: "Harbor:champion", decision: "rejected", override_type: "dismiss" });
    expect(text()).toContain("All 1 NBA matches have an answer.");
  });

  it("says which half was not saved", async () => {
    answers = plan({ status: 422, json: { detail: "no" } });
    await openOld("eval");
    await press("Bad match");
    expect(text()).toContain("Your answer is saved. It was not added to the NBA list.");
  });

  it.each(UNCLEAR)("does not say it was not added when %s", async (_why, answer) => {
    answers = plan(answer);
    await openOld("eval");
    await press("Bad match");
    expect(text()).toContain("Your answer is saved.");
    saysItIsUnclear();
  });

  it.each(UNCLEAR)("reads the list again when %s after taking a fix out", async (_why, answer) => {
    const list = `GET ${LIST}`;
    answers = { ...plan(), [`DELETE ${LIST}/override/5`]: () => ((answers[list] = { json: { overrides: [] } }), answer) };
    await openOld("eval");
    expect(text()).toContain("Summit:champion");
    await press("Undo");
    expect(text()).not.toContain("Summit:champion");
    saysItIsUnclear();
  });

  it("removes a saved fix, with the second token", async () => {
    answers = plan();
    await openOld("eval");
    await press("Undo");
    expect(writes()).toHaveLength(1);
    expect(writes()[0]).toMatchObject({
      method: "DELETE",
      path: `${LIST}/override/5`,
      headers: { "X-Admin-Destructive-Token": "second-token" },
    });
  });
});

describe("4b. feature or skip a market (was half of /admin/eval)", () => {
  const plan = (save: Answer = { json: { ok: true } }) => ({
    "GET /api/futures/faceted": (s: Sent) => ({
      json: {
        markets:
          s.params.category === "weather"
            ? [{ id: 31, name: "A made-up storm market", llm_sport_category: "weather", source: "kalshi", resolution_date: null, top_outcomes: [], outcome_count: 0 }]
            : [],
      },
    }),
    "GET /api/admin/eval/decisions": { json: { decisions: [] } },
    "POST /api/admin/eval/decision": save,
  });
  const openIt = async () => {
    mockAddress = new URL("https://www.bainluck.com/admin/discover-quality?tab=review&view=feature");
    await openHere();
  };

  it.each([
    ["Feature", "interesting"],
    ["Skip", "skip"],
    ["Never", "never"],
  ])("%s is saved as %s", async (label, decision) => {
    answers = plan();
    await openIt();
    await press(label);
    expect(writes()).toHaveLength(1);
    expect(writes()[0].params).toMatchObject({ source_name: "futures:31", decision, category: "futures" });
    expect(text()).toContain("Page 1 is done.");
  });

  it("keeps the market on screen when the answer was not saved", async () => {
    answers = plan({ status: 422, json: { detail: "no" } });
    await openIt();
    await press("Feature");
    expect(text()).toContain("Not saved.");
    expect(text()).toContain("A made-up storm market");
  });

  it.each(UNCLEAR)("keeps the market on screen, and does not say it was not saved, when %s", async (_why, answer) => {
    answers = plan(answer);
    await openIt();
    await press("Feature");
    saysItIsUnclear();
    expect(text()).toContain("A made-up storm market");
  });
});

describe("5. rebuild the cohorts (was /admin/cohort-views)", () => {
  it("starts the rebuild and says how it went", async () => {
    answers = {
      "GET /api/admin/cohort-market-type": { json: { rows: 0, cohorts: 0, sufficient: 0, by_ece: [] } },
      "POST /api/admin/cohort-market-type/build": { json: { status: "queued" } },
    };
    await openOld("cohort-views");
    await press("Rebuild cohorts");
    expect(writes().map((w) => w.path)).toEqual(["/api/admin/cohort-market-type/build"]);
    expect(text()).toContain("Started (queued).");

    answers["POST /api/admin/cohort-market-type/build"] = { status: 409, json: {} };
    await press("Rebuild cohorts");
    expect(text()).toContain("Not started.");

    answers["POST /api/admin/cohort-market-type/build"] = "lost";
    await press("Rebuild cohorts");
    saysItIsUnclear();
  });
});

describe("6. refresh the real sets (was /admin/kit-v1-real-sets)", () => {
  it("asks the worker for a fresh build", async () => {
    const REPORT = "/api/containers/preview/kit-v1-real-sets";
    answers = {
      [`GET ${REPORT}`]: {
        json: { kit_version: 1, generated_at: null, total_sets: 0, fitting_count: 0, kept_today_count: 0, top_10: [], fitting_beyond_top_10: [], kept_today: [] },
      },
      [`POST ${REPORT}/refresh`]: { json: { status: "queued", task_id: "t-1" } },
    };
    await openOld("kit-v1-real-sets");
    await press("Refresh");
    expect(writes().map((w) => w.path)).toEqual([`${REPORT}/refresh`]);
    expect(text()).toContain("Being built (t-1).");
  });
});

describe("7. keep or kill a grouping (was /admin/groupings-preview)", () => {
  it("saves the answer and moves the keep rate", async () => {
    const PROPOSALS = "/api/admin/ranking-judgments/machinery-proposals";
    answers = {
      "GET /api/feed": { json: { items: [] } },
      [`GET ${PROPOSALS}`]: {
        json: { today: "2025-11-10", today_verdicts: {}, latest_verdicts: {}, by_day: [], overall: { keep: 0, kill: 0, total: 0, keep_rate: null }, total_rows: 0 },
      },
      "GET /api/containers/preview/kit-pages": {
        json: {
          status: "ok",
          pages: [
            { slug: "harbor-races", title: "Harbor races", kicker: "SPORTS", covered_market_ids: [101, 102], sections: [{ id: "s1", common_headline: "Top contenders" }] },
          ],
        },
      },
      [`POST ${PROPOSALS}`]: { json: { ok: true } },
    };
    await openOld("groupings-preview");
    expect(text()).toContain("none answered yet");
    await press("Kill");
    expect(writes()).toHaveLength(1);
    expect(writes()[0]).toMatchObject({
      path: PROPOSALS,
      body: { grouping_id: "roundup:machinery-harbor-races", label: "kill", member_ids: [101, 102] },
    });
    expect(text()).toContain("0% kept so far (0 of 1)");
  });
});
