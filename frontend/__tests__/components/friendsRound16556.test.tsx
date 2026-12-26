/** @jest-environment jsdom */
/**
 * `/grade` for friends and family (#16556): link, warm-up, sign in, six pairs, done.
 *
 * What these hold down: the warm-up saves nothing, every saved answer carries the
 * account, no screen shows money or an internal name, no number shows before its
 * guess, and a lost reply, a second tap or a second tab never loses or doubles a pick.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import type { RoundCard, RoundPage, Side } from "@/lib/friendsRound";

type SignIn = () => Promise<void>;
let mockUser: { uid: string } | null;
let mockToken: string | null;
let mockSignIn: SignIn;
const mockProviders: string[] = [];

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => ({
    user: mockUser,
    isLoading: false,
    signInWithGoogle: () => (mockProviders.push("google"), mockSignIn()),
    signInWithApple: () => (mockProviders.push("apple"), mockSignIn()),
  }),
}));
jest.mock("@/lib/firebase", () => ({
  BACKEND_AUTH_KEY: "bainluck_backendAuth",
  preloadFirebaseAuth: async () => undefined,
  getIdTokenAfterAuthReady: async () => mockToken,
}));
jest.mock("@/hooks/useAuth", () => ({ SIGNED_IN_MARKER: "bainluck_wasSignedIn" }));

import FriendsRound from "@/components/grade/FriendsRound";
import { useFriendsRound } from "@/hooks/useFriendsRound";
import { GUESS_FIRST_RESULT_EVENT } from "@/lib/analytics/consentBanner";
import { forgetLinkCode, HIDE_CODE_SCRIPT, takeLinkCode } from "@/lib/roundLink";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const CODE = "a-made-up-code-for-tests";

// ── A stand-in server with the real one's addresses, answers and refusals ───

const card = (id: number): RoundCard => ({
  market_id: id,
  title: `Will invented place ${id} open its doors?`,
  kind: "yes_no",
  options: [
    { id: "yes", label: "Yes" },
    { id: "no", label: "No" },
  ],
  category: "culture",
  llm_sport_category: "culture",
  image_url: null,
  resolution_date: null,
});
const answered = (option: string) => ({
  picked: option,
  picked_label: option === "yes" ? "Yes" : "No",
  picked_percent: option === "yes" ? 62 : 38,
  favorite_label: "Yes",
  favorite_percent: 62,
  off: option === "yes" ? 0 : 24,
  right: option === "yes",
  options: [
    { id: "yes", label: "Yes", percent: 62 },
    { id: "no", label: "No", percent: 38 },
  ],
});

interface Call {
  path: string;
  body: Record<string, unknown>;
  token: string | null;
}
type Reply = { status: number; json: unknown };

let calls: Call[];
let round: RoundPage;
/** Replaces the next answer to one address: a reply, or "lost" for no reply at all. */
let next: Partial<Record<string, Reply | "lost" | Promise<Reply>>>;
let linkIsOn: boolean;
let joined: boolean;

const ok = (json: unknown): Reply => ({ status: 200, json });
const no = (status: number, detail: string): Reply => ({ status, json: { detail } });

function server({ path, body, token }: Call): Reply {
  if (path === "open") return linkIsOn ? ok({ a: card(91), b: card(92) }) : no(410, "This link does not work.");
  if (path === "warm-up") {
    const picks = body as Record<Side, { option: string }>;
    return ok({ a: answered(picks.a.option), b: answered(picks.b.option) });
  }
  if (!token) return no(401, "Sign in first.");
  const helper = token === "token-of-helper" || token === "token-of-admin";
  if (path === "join") {
    if (!linkIsOn) return no(410, "This link does not work.");
    joined = true;
    return ok({ ...round, helper });
  }
  // A paid helper is let in by their level, and gets a round only by a link.
  if (path === "round" && helper) return ok({ owner: false, helper });
  if (!joined && !helper) return no(403, "Open the link you were sent to play.");
  if (path === "round") return ok({ ...round, helper });
  const pairs = round.round!.pairs;
  const pair = pairs.find((p) => p.id === body.pair_id)!;
  if (path === "guesses") {
    pair.answers ??= { a: answered(String(body.a)), b: answered(String(body.b)) };
    return ok(pair.answers);
  }
  pair.verdict = body.verdict as (typeof pair)["verdict"];
  const over = pairs.every((p) => p.verdict);
  return ok({
    result: over
      ? { pairs: 6, guesses: 12, right: 7, closest_miss: 1, streak: 4, line: "You and the world mostly agree." }
      : null,
  });
}

let host: HTMLDivElement;
let root: Root;
const screens: string[] = [];

const text = () => host.textContent ?? "";
const settle = async () => {
  for (let i = 0; i < 6; i += 1) await act(async () => new Promise((r) => setTimeout(r, 0)));
  screens.push(text());
};
const buttons = (within: ParentNode = host) => [...within.querySelectorAll<HTMLElement>("button, a")];
const press = async (label: string, within?: ParentNode) => {
  const found = buttons(within).find((b) => b.textContent?.trim() === label);
  if (!found) throw new Error(`Nothing says "${label}". On screen: ${text()}`);
  await act(async () => found.click());
  await settle();
};
const guess = (side: Side, label: string) => press(label, host.querySelector(`[data-testid="round-card-${side}"]`)!);
const open = async (hash = "") => {
  window.history.replaceState(null, "", `/grade${hash}`);
  await act(async () => root.render(<FriendsRound />));
  await settle();
};
const paths = () => calls.map((c) => c.path);
const signedIn = (uid = "someone") => {
  mockUser = { uid };
  mockToken = `token-of-${uid}`;
  window.localStorage.setItem("bainluck_wasSignedIn", "true");
};

beforeEach(() => {
  calls = [];
  next = {};
  screens.length = 0;
  mockProviders.length = 0;
  linkIsOn = true;
  joined = false;
  mockUser = null;
  mockToken = null;
  mockSignIn = async () => signedIn();
  round = {
    streak: 3,
    owner: false,
    round: {
      id: "round_1",
      number: 6,
      result: null,
      pairs: Array.from({ length: 6 }, (_, i) => ({
        id: `pair_${i + 1}`,
        a: card(i * 2 + 1),
        b: card(i * 2 + 2),
        answers: null,
        verdict: null,
      })),
    },
  };
  window.localStorage.clear();
  window.sessionStorage.clear();
  delete window.__roundLink;
  window.scrollTo = jest.fn();
  global.fetch = jest.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = new URL(String(input));
    expect(`${url.search}${url.hash}`).toBe("");
    const token = new Headers(init.headers).get("Authorization")?.replace("Bearer ", "") ?? null;
    const call = { path: url.pathname.split("/").pop()!, body: JSON.parse(String(init.body)), token };
    calls.push(call);
    const planned = next[call.path];
    delete next[call.path];
    if (planned === "lost") {
      server(call); // it was saved, and only the reply is gone
      throw new TypeError("Failed to fetch");
    }
    const { status, json } = (await planned) ?? server(call);
    return { ok: status < 400, status, json: async () => JSON.parse(JSON.stringify(json)) } as Response;
  }) as typeof fetch;
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

// ── The whole way through ──────────────────────────────────────────────────

it("goes from a link to a finished round, and saves only what belongs to an account", async () => {
  const ended = jest.fn();
  window.addEventListener(GUESS_FIRST_RESULT_EVENT, ended);
  await open(`#invite=${CODE}`);
  expect(window.location.hash).toBe("");
  expect(text()).toContain("Warm-up");
  expect(text()).toContain("not saved");
  expect(text()).not.toContain("%");

  await guess("a", "No");
  await guess("b", "Yes");
  expect(text()).toContain("62%");
  expect(text()).toContain("You said No");
  await press("A");

  // Nothing has been saved, and nobody has been asked who they are until now.
  expect(paths()).toEqual(["open", "warm-up"]);
  expect(calls.every((c) => c.token === null)).toBe(true);
  expect(text()).toContain("Sign in to save your picks");
  expect(text()).toContain("up to six pairs"); // a round can be as short as three
  await press("Continue with Google");
  expect(mockProviders).toEqual(["google"]);
  expect(calls[2]).toEqual({ path: "join", body: { token: CODE, seen: [91, 92] }, token: "token-of-someone" });

  const verdicts = [
    ["A", "a_better"],
    ["B", "b_better"],
    ["Both", "both_great"],
    ["Neither", "both_dull"],
    ["A", "a_better"],
    ["B", "b_better"],
  ] as const;
  for (const [i, [label]] of verdicts.entries()) {
    expect(text()).toContain(`Pair ${i + 1} of 6`);
    expect(text()).not.toContain("%");
    expect(ended).not.toHaveBeenCalled();
    await guess("a", "Yes");
    await guess("b", "No");
    await press(label);
  }
  expect(calls.slice(3).map((c) => [c.path, c.body.pair_id, c.body.verdict])).toEqual(
    verdicts.flatMap(([, verdict], i) => [
      ["guesses", `pair_${i + 1}`, undefined],
      ["pick", `pair_${i + 1}`, verdict],
    ]),
  );
  expect(calls.slice(2).every((c) => c.token === "token-of-someone")).toBe(true);
  expect(text()).toContain("Nice round");
  expect(text()).toContain("7 of 12");
  expect(text()).toContain("1 point off");
  expect(text()).toContain("4 days");
  expect(ended).toHaveBeenCalledTimes(1);

  // 1A, and nothing internal: on every screen of the visit, not only the last.
  expect(screens.length).toBeGreaterThan(20);
  for (const screen of screens) {
    expect(screen).not.toMatch(/\$|wallet|balance|earn|payout|cents|\bpaid\b|helper|inbox|draft|admin|labeler|\bset\b/i);
  }
  expect(host.querySelectorAll('a[href="/grade/arena"]')).toHaveLength(0);
  // The code is used up: it is not kept, and never went anywhere but the body.
  expect(window.sessionStorage).toHaveLength(0);
  window.removeEventListener(GUESS_FIRST_RESULT_EVENT, ended);
});

it("asks nobody to sign in who already has", async () => {
  signedIn();
  await open(`#invite=${CODE}`);
  await guess("a", "Yes");
  await guess("b", "Yes");
  await press("Neither");
  expect(text()).toContain("Pair 1 of 6");
  expect(mockProviders).toEqual([]);
  expect(paths()).toEqual(["round", "open", "warm-up", "join"]);
});

it("brings somebody who already plays back to where they were", async () => {
  signedIn();
  joined = true;
  const pairs = round.round!.pairs;
  Object.assign(pairs[0], { answers: { a: answered("yes"), b: answered("no") }, verdict: "a_better" });
  Object.assign(pairs[1], { answers: { a: answered("yes"), b: answered("no") } });
  await open();
  expect(text()).toContain("Pair 2 of 6");
  expect(text()).toContain("Which was more fun to play?");
  expect(paths()).toEqual(["round"]);
});

// ── Who sees what ──────────────────────────────────────────────────────────

it.each([
  [true, 1],
  [false, 0],
])("offers the private sets to the owner only (owner: %s)", async (owner, links) => {
  signedIn();
  joined = true;
  round.owner = owner;
  await open();
  expect(host.querySelectorAll('a[href="/grade/arena"]')).toHaveLength(links);
  expect(text()).not.toContain("paid");
});

it("takes a signed-out owner's link to his sets off the page", async () => {
  signedIn();
  joined = true;
  round.owner = true;
  await open();
  mockUser = null;
  mockToken = null;
  window.localStorage.clear();
  await act(async () => root.render(<FriendsRound />));
  await settle();
  expect(text()).toContain("This page opens with a link");
  expect(host.querySelectorAll('a[href="/grade/arena"]')).toHaveLength(0);
});

describe("a paid helper", () => {
  const leave = jest.fn();
  function Probe() {
    return <p>{useFriendsRound(leave).screen.at}</p>;
  }
  /** Arriving anew in this tab, as a reload or a second visit does. */
  const arrive = async (hash: string) => {
    await act(async () => root.unmount());
    root = createRoot(host);
    window.history.replaceState(null, "", `/grade${hash}`);
    await act(async () => root.render(<Probe />));
    await settle();
  };
  const finish = async () => {
    for (const pair of round.round!.pairs) {
      if (pair.verdict) continue;
      await guess("a", "Yes");
      await guess("b", "Yes");
      await press("A");
    }
  };
  beforeEach(() => {
    leave.mockClear();
    signedIn("helper");
  });

  it("goes to the page that pays on every visit without a link, before and after playing by one", async () => {
    await arrive("");
    expect(leave.mock.calls).toEqual([["/grade/arena"]]);
    await arrive(`#invite=${CODE}`);
    expect(text()).toBe("play");
    expect(leave).toHaveBeenCalledTimes(1);
    // The same tab, half way through that round. Nothing of the link is left behind in it.
    await arrive("");
    expect(leave).toHaveBeenCalledTimes(2);
    expect(text()).not.toBe("play");
    expect(paths()).toEqual(["round", "round", "join", "round"]);
  });

  it.each(["helper", "admin"])(
    "is told on every screen of a round that picks count for %s, with one link to Taste Arena",
    async (role) => {
      signedIn(role);
      const toldAndShown = () =>
        text().includes("Signed in as a helper — your picks here count too.") &&
        !text().match(/\$|wallet|cents/i) &&
        host.querySelectorAll('a[href="/grade/arena"]').length === 1 &&
        host.querySelector('a[href="/grade/arena"]')?.textContent?.trim() === "Go to Taste Arena";
      await open(`#invite=${CODE}`);
      expect(text()).toContain("Pair 1 of 6");
      expect(toldAndShown()).toBe(true);
      await guess("a", "Yes");
      await guess("b", "Yes");
      expect(text()).toContain("Which was more fun to play?");
      expect(toldAndShown()).toBe(true);
      await press("A");
      await finish();
      expect(text()).toContain("Nice round");
      expect(toldAndShown()).toBe(true);
    },
  );

  it("plays again by the link this page was opened with", async () => {
    await open(`#invite=${CODE}`);
    await finish();
    round.round!.pairs.forEach((pair) => Object.assign(pair, { answers: null, verdict: null }));
    calls = [];
    await press("Play again");
    expect(calls.map((c) => [c.path, c.body.token])).toEqual([
      ["round", undefined],
      ["join", CODE],
    ]);
    expect(text()).toContain("Pair 1 of 6");
  });

  it("is not sent away when there are too few cards", async () => {
    next.join = ok({ streak: 0, owner: false, helper: true, round: null, no_cards: "too_few" });
    await arrive(`#invite=${CODE}`);
    expect(text()).toBe("no_cards");
    expect(leave).not.toHaveBeenCalled();
  });
});

it("says so when a link does not work, and still lets in somebody who already plays", async () => {
  linkIsOn = false;
  await open(`#invite=${CODE}`);
  expect(text()).toContain("This link does not work");
  joined = true;
  await press("Continue with Apple");
  expect(mockProviders).toEqual(["apple"]);
  expect(text()).toContain("Pair 1 of 6");
});

it("asks for a link when there is none, and passes on why an account was refused", async () => {
  await open();
  expect(text()).toContain("This page opens with a link");
  expect(calls).toEqual([]);
  next.round = no(403, "This account cannot play any more. Ask whoever invited you.");
  await press("Continue with Google");
  expect(text()).toContain("This account cannot play any more. Ask whoever invited you.");
});

// ── When something goes wrong ──────────────────────────────────────────────

it("never calls a failed read an empty one", async () => {
  signedIn();
  joined = true;
  next.round = no(503, "Could not load the cards. Try again in a minute.");
  await open();
  expect(text()).toContain("The cards did not load");
  expect(text()).not.toContain("played them all");
  await press("Try again");
  expect(text()).toContain("Pair 1 of 6");
});

it("says there is nothing left only when the server says it", async () => {
  signedIn();
  joined = true;
  next.round = ok({ streak: 3, owner: false, helper: false, round: null, no_cards: "played" });
  await open();
  expect(text()).toContain("You have played them all");
  expect(text()).not.toContain("Not enough cards");
});

it("tells a newcomer there are too few cards before they practice or sign in, and keeps the link", async () => {
  next.open = ok({ no_cards: "too_few" });
  await open(`#invite=${CODE}`);
  expect(text()).toContain("Not enough cards right now");
  expect(text()).toContain("open your link again tomorrow");
  expect(text()).not.toMatch(/played them all|sign in|warm-up/i);
  // The next day, in the same tab.
  await act(async () => root.unmount());
  root = createRoot(host);
  await open();
  expect(paths()).toEqual(["open", "open"]);
  expect(text()).toContain("Warm-up");
});

it("never tells somebody who has just signed in that they have played them all", async () => {
  await open(`#invite=${CODE}`);
  await guess("a", "Yes");
  await guess("b", "Yes");
  await press("A");
  next.join = ok({ streak: 0, owner: false, helper: false, round: null, no_cards: "too_few" });
  await press("Continue with Google");
  expect(text()).toContain("Not enough cards right now");
  expect(text()).not.toContain("played them all");
  // They are in now, so coming back needs no link.
  expect(window.sessionStorage).toHaveLength(0);
});

it("does not send somebody who already plays looking for a link", async () => {
  signedIn();
  joined = true;
  next.round = ok({ streak: 3, owner: false, helper: false, round: null, no_cards: "too_few" });
  await open();
  expect(text()).toContain("Not enough cards right now");
  expect(text()).toContain("come back tomorrow");
  expect(text()).not.toMatch(/your link|played them all/);
});

it("keeps both guesses on screen when the reply is lost, and sends the same ones again", async () => {
  signedIn();
  joined = true;
  await open();
  next.guesses = "lost";
  await guess("a", "No");
  await guess("b", "Yes");
  expect(text()).toContain("You seem to be offline.");
  const pressed = [...host.querySelectorAll('[aria-pressed="true"]')].map((b) => b.textContent);
  expect(pressed).toEqual(["No", "Yes"]);
  await press("Try again");
  expect(text()).toContain("Which was more fun to play?");
  const [first, second] = calls.filter((c) => c.path === "guesses");
  expect([second.body.pair_id, second.body.a, second.body.b]).toEqual([first.body.pair_id, "no", "yes"]);
});

it("sends one pick however fast it is tapped", async () => {
  signedIn();
  joined = true;
  await open();
  await guess("a", "Yes");
  await guess("b", "Yes");
  let answer = (_: Reply) => {};
  next.pick = new Promise<Reply>((done) => (answer = done));
  const both = buttons().find((b) => b.textContent === "Both")!;
  await act(async () => {
    both.click();
    both.click();
  });
  await act(async () => both.click());
  await act(async () => answer(ok({ result: null })));
  await settle();
  expect(calls.filter((c) => c.path === "pick")).toHaveLength(1);
  expect(text()).toContain("Pair 2 of 6");
});

it("goes back to change a pick, never a guess whose answer has been seen", async () => {
  signedIn();
  joined = true;
  await open();
  expect(buttons().some((b) => b.textContent?.includes("Back"))).toBe(false);
  await guess("a", "No");
  await guess("b", "Yes");
  await press("A");
  await press("‹ Back");
  expect(text()).toContain("Pair 1 of 6");
  expect(text()).toContain("You said No");
  expect(buttons().find((b) => b.textContent === "A")?.getAttribute("aria-pressed")).toBe("true");
  await press("B");
  expect(text()).toContain("Pair 2 of 6");
  const picks = calls.filter((c) => c.path === "pick").map((c) => [c.body.pair_id, c.body.verdict]);
  expect(picks).toEqual([
    ["pair_1", "a_better"],
    ["pair_1", "b_better"],
  ]);
});

it("starts again from the server when another tab has moved on", async () => {
  signedIn();
  joined = true;
  await open();
  await guess("a", "Yes");
  await guess("b", "Yes");
  next.pick = no(409, "That round is over. Start a new one.");
  round.round!.pairs[0].verdict = "a_better";
  await press("A");
  expect(paths().slice(-2)).toEqual(["pick", "round"]);
  expect(text()).toContain("Pair 2 of 6");
});

it("says what to do when signing in does not finish, and keeps the link", async () => {
  await open(`#invite=${CODE}`);
  await guess("a", "Yes");
  await guess("b", "Yes");
  await press("A");
  mockSignIn = async () => undefined;
  await press("Continue with Google");
  expect(text()).toContain("Sign-in did not finish.");
  expect(paths()).toEqual(["open", "warm-up"]);
  mockSignIn = async () => signedIn();
  await press("Continue with Apple");
  expect(calls.at(-1)).toMatchObject({ path: "join", body: { token: CODE } });
  expect(text()).toContain("Pair 1 of 6");
});

it("waits for a new account that is still being made", async () => {
  await open(`#invite=${CODE}`);
  await guess("a", "Yes");
  await guess("b", "Yes");
  await press("A");
  next.join = no(401, "User not found.");
  await press("Continue with Google");
  await act(async () => new Promise((r) => setTimeout(r, 450)));
  await settle();
  // The account is made here too, so the second try cannot be too early.
  expect(paths().slice(2)).toEqual(["join", "google", "join"]);
  expect(text()).toContain("Pair 1 of 6");
});

it("goes on with the round when the account shows up late, and starts over when it changes", async () => {
  mockSignIn = async () => {
    signedIn();
    mockUser = null; // a first Google sign-in: there is a token before there is a user
  };
  await open(`#invite=${CODE}`);
  await guess("a", "Yes");
  await guess("b", "Yes");
  await press("A");
  await press("Continue with Google");
  await guess("a", "No");
  const before = calls.length;
  signedIn();
  await act(async () => root.render(<FriendsRound />));
  await settle();
  expect(calls).toHaveLength(before);
  expect(host.querySelectorAll('[aria-pressed="true"]')).toHaveLength(1);

  mockUser = null;
  mockToken = null;
  window.localStorage.clear();
  await act(async () => root.render(<FriendsRound />));
  await settle();
  expect(text()).toContain("This page opens with a link");
});

// ── The code in the link ───────────────────────────────────────────────────

describe("the code in the link", () => {
  const visit = (hash: string) => {
    window.history.replaceState(null, "", `/grade?from=text${hash}`);
    new Function(HIDE_CODE_SCRIPT)();
  };

  it("leaves the address before any other script runs, and lasts one tab", () => {
    visit(`#invite=${CODE}`);
    expect(window.location.href).toMatch(/\/grade\?from=text$/);
    expect(takeLinkCode()).toBe(CODE);
    expect(window.__roundLink).toBeUndefined();
    expect(takeLinkCode()).toBe(CODE); // a reload in the middle of signing in
    forgetLinkCode();
    expect(takeLinkCode()).toBeNull();
  });

  it.each(["", "#invite=", "#invite=short", "#invite=not/a%20code!", "#elsewhere"])("ignores %p", (hash) => {
    visit(hash);
    expect(takeLinkCode()).toBeNull();
  });

  it("still works when the browser blocks storage", () => {
    const blocked = jest.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("blocked");
    });
    visit(`#invite=${CODE}`);
    expect(takeLinkCode()).toBe(CODE);
    blocked.mockRestore();
  });
});
