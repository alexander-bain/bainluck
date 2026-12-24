/** @jest-environment jsdom */
/**
 * #16662: Your Probability Radar & Taste Profile, on My Stuff, after a game and
 * after a round of pairs.
 *
 * What these hold down:
 *  - Locked, the card says what is inside and exactly what unlocks it, and never
 *    sends somebody to a page that is closed to them.
 *  - The sentence under the bar is the server's, word for word, on all three pages.
 *  - Numbers from few picks are shown as an early read, never as a strength.
 *  - A radar that could not be read says so. It is never drawn as an empty one,
 *    and a signed-out visitor is shown nothing.
 *  - The page asks the server to add an edition only when the read says to.
 *
 * Every name, market and number is made up.
 */
import fs from "fs";
import path from "path";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import ProbabilityRadarCard, { ProbabilityRadarCardView } from "@/components/radar/ProbabilityRadarCard";
import RadarProgressStrip, { RadarProgressStripView } from "@/components/radar/RadarProgressStrip";
import { useProbabilityRadar, type RadarState } from "@/hooks/useProbabilityRadar";
import { ALL_COPY_BANS, FUTURE_PROMISE_BANS, findBannedCopy } from "@/lib/copyBans";
import { isRadar, leanWords, signedPoints, type ProbabilityRadar } from "@/lib/probabilityRadar";

import { EDITION_1_THIN, EDITION_2, LOCKED_FRIEND, LOCKED_READER } from "../fixtures/probabilityRadar16662";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

const mockAuth: { current: unknown; broken: boolean } = { current: null, broken: false };
jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => {
    if (mockAuth.broken) throw new Error("made-up fault inside the radar");
    return mockAuth.current;
  },
}));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

// ── A small stand for drawing things and reading them back ──────────────────

let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
});

const draw = (node: React.ReactNode) => act(() => root.render(node));
const words = (el: Element | null | undefined) => (el?.textContent ?? "").replace(/\s+/g, " ").trim();
const maybe = (id: string, within: ParentNode = host) => within.querySelector<HTMLElement>(`[data-testid="${id}"]`);
const get = (id: string, within: ParentNode = host) => {
  const el = maybe(id, within);
  if (!el) throw new Error(`nothing drawn with test id ${id}`);
  return el;
};
const click = (el: Element) => act(() => (el as HTMLElement).click());
const hrefs = (within: ParentNode) =>
  Array.from(within.querySelectorAll("a")).map((a) => [words(a), a.getAttribute("href")]);
const bar = (within: ParentNode = host) => within.querySelector<HTMLElement>('[role="progressbar"]');

const ready = (radar: ProbabilityRadar, unlockedNow: number | null = null): RadarState => ({
  status: "ready",
  radar,
  unlockedNow,
});

describe("the card on My Stuff, locked", () => {
  test("says what is inside, how far along it is, and what unlocks it", () => {
    draw(<ProbabilityRadarCardView state={ready(LOCKED_FRIEND)} />);
    const card = get("probability-radar-card");
    expect(card.id).toBe("probability-radar");
    expect(words(card.querySelector("h2"))).toBe("Your Probability Radar");
    const locked = words(get("radar-locked"));
    for (const name of ["Where you beat pure luck", "Which way you lean", "Your Taste Radar"]) {
      expect(locked).toContain(name);
    }
    expect(words(get("radar-progress-line"))).toBe(
      "Edition 1 is 67% unlocked. Grade 2 more pairs or finish today's Daily to unlock your scout report.",
    );
    expect(bar()?.getAttribute("aria-valuenow")).toBe("67");
    expect(bar()?.getAttribute("aria-label")).toBe("Edition 1 unlocked");
    expect(hrefs(get("radar-steps"))).toEqual([
      ["Grade pairs", "/grade"],
      ["Today's Daily", "/guess"],
    ]);
    // Nothing to open, and no number that was never worked out.
    expect(maybe("radar-open")).toBeNull();
    expect(maybe("radar-headline")).toBeNull();
    expect(maybe("radar-edition-badge")).toBeNull();
    expect(maybe("radar-scout-report")).toBeNull();
  });

  test("a reader the grading page is closed to is only offered the game", () => {
    draw(<ProbabilityRadarCardView state={ready(LOCKED_READER)} />);
    const card = get("probability-radar-card");
    expect(words(card)).not.toContain("Your Taste Radar");
    expect(hrefs(get("radar-steps"))).toEqual([["Today's Daily", "/guess"]]);
    expect(card.querySelector('a[href="/grade"]')).toBeNull();
    expect(words(get("radar-progress-line"))).toBe(
      "Edition 1 is 0% unlocked. Finish today's Daily to unlock your scout report.",
    );
  });
});

describe("the card on My Stuff, unlocked", () => {
  test("closed: the report, three headline numbers and the bar to the next edition", () => {
    draw(<ProbabilityRadarCardView state={ready(EDITION_2)} />);
    expect(words(get("radar-edition-badge"))).toBe("Edition 2");
    expect(words(get("radar-scout-report"))).toBe(EDITION_2.edition!.scout.text);
    const headline = words(get("radar-headline"));
    expect(headline).toContain("Sharpest75%Movies, TV and music");
    expect(headline).toContain("Your lean+14on long shots");
    expect(headline).toContain("Most fun82%World and money");
    expect(words(get("radar-progress-line"))).toBe(EDITION_2.progress.line);
    expect(bar()?.getAttribute("aria-label")).toBe("Edition 3 unlocked");
    // The rest waits until it is asked for.
    expect(get("radar-open").getAttribute("aria-expanded")).toBe("false");
    expect(get("radar-details").hidden).toBe(true);
    expect(maybe("radar-accuracy")).toBeNull();
  });

  test("an edition added on this visit is marked new", () => {
    draw(<ProbabilityRadarCardView state={ready(EDITION_2, 2)} />);
    expect(words(get("radar-edition-badge"))).toBe("New · Edition 2");
  });

  test("open: every number with its count, and what moved since the last edition", () => {
    draw(<ProbabilityRadarCardView state={ready(EDITION_2)} />);
    click(get("radar-open"));
    expect(get("radar-open").getAttribute("aria-expanded")).toBe("true");
    expect(get("radar-open").getAttribute("aria-controls")).toBe(get("radar-details").id);
    expect(get("radar-details").hidden).toBe(false);

    expect(words(get("radar-delta"))).toBe("Since Edition 1: your Sports accuracy moved +9 points (39% to 48%).");
    expect(words(get("radar-accuracy-screen"))).toBe("Movies, TV and music75%+25 points against luck · 12 picks");
    expect(words(get("radar-accuracy-sports"))).toBe("Sports48%\u22122 points against luck · 23 picks");
    expect(words(get("radar-bias-long_shots"))).toBe("Long shots (under 25%)+14You guess 14 points high · 9 picks");
    expect(words(get("radar-bias-favorites"))).toContain("You guess 12 points low · 7 picks");
    expect(words(get("radar-bias-underdogs"))).toContain("Within 2 points of the world's number · 11 picks");
    expect(words(get("radar-taste-world"))).toBe("World and money82%82% likely to enjoy · you picked 9 of 11");
    expect(hrefs(get("radar-wheelhouse")).map(([, href]) => href)).toEqual([
      "/futures/9101",
      "/futures/9102",
      "/futures/9103",
    ]);

    click(get("radar-open"));
    expect(get("radar-details").hidden).toBe(true);
    expect(maybe("radar-accuracy")).toBeNull();
  });

  test("few picks are an early read, never a strength", () => {
    draw(<ProbabilityRadarCardView state={ready(EDITION_2)} startOpen />);
    expect(words(get("radar-accuracy-odd"))).toBe("Odd stuff67%Early read · 3 picks so far");
    expect(words(get("radar-taste-tech"))).toContain("Early read · 3 cards so far");
    expect(words(get("radar-taste-tech"))).not.toContain("likely to enjoy");
  });

  test("a first edition from one Daily claims nothing it has not measured", () => {
    draw(<ProbabilityRadarCardView state={ready(EDITION_1_THIN, 1)} startOpen />);
    const headline = words(get("radar-headline"));
    expect(headline).toContain("Right so far75%of 4 calls");
    expect(headline).toContain("Your leanSoonafter 5 slider picks");
    // Grading is closed to this reader: no taste tile, no taste section, no way in.
    expect(headline).toContain("Game picks5in your record");
    expect(headline).not.toContain("Most fun");
    expect(maybe("radar-taste")).toBeNull();
    expect(maybe("radar-wheelhouse")).toBeNull();
    expect(maybe("radar-delta")).toBeNull();
    expect(host.querySelector('a[href="/grade"]')).toBeNull();
    expect(words(get("probability-radar-card"))).not.toMatch(/[—–]|NaN|undefined|null/);
    expect(words(get("radar-scout-report"))).toContain("where pure luck gets 50%");
  });
});

describe("the card when there is nothing to show, or it could not be read", () => {
  test("signed out: nothing at all", () => {
    draw(<ProbabilityRadarCardView state={{ status: "signed_out" }} />);
    expect(host.innerHTML).toBe("");
  });

  test("could not be read: it says so and offers another try, not an empty radar", () => {
    const retry = jest.fn();
    draw(
      <ProbabilityRadarCardView
        state={{ status: "error", message: "Could not load your radar. Try again in a minute.", retry }}
      />,
    );
    const alert = host.querySelector('[role="alert"]');
    expect(words(alert)).toContain("Could not load your radar. Try again in a minute.");
    expect(maybe("radar-locked")).toBeNull();
    expect(bar()).toBeNull();
    click(alert!.querySelector("button")!);
    expect(retry).toHaveBeenCalledTimes(1);
  });

  test("loading: a placeholder that already takes the card's room", () => {
    draw(<ProbabilityRadarCardView state={{ status: "loading" }} />);
    expect(host.querySelector('[role="status"]')?.getAttribute("aria-label")).toBe("Loading your Probability Radar");
    expect(get("probability-radar-card").className).toContain("min-h-[34rem]");
    expect(bar()).toBeNull();
  });
});

describe("the strip after a game and after a round of pairs", () => {
  test.each([
    ["game", EDITION_2, "You are on Edition 2.", "See your radar"],
    ["grade", EDITION_2, "You are on Edition 2.", "See your radar"],
    ["game", LOCKED_READER, "Your scout report is still locked.", "See what is inside"],
    ["grade", LOCKED_FRIEND, "Your scout report is still locked.", "See what is inside"],
  ] as const)("after a %s: the bar, the server's sentence and the way to the card", (surface, radar, status, link) => {
    draw(<RadarProgressStripView surface={surface} state={ready(radar)} />);
    const strip = get(`radar-strip-${surface}`);
    expect(words(strip.querySelector("h2"))).toBe("Your Probability Radar");
    expect(words(get("radar-strip-status", strip))).toBe(status);
    expect(words(get("radar-progress-line", strip))).toBe(radar.progress.line);
    expect(bar(strip)?.getAttribute("aria-valuenow")).toBe(String(radar.progress.percent));
    expect(hrefs(strip)).toEqual([[link, "/my-stuff#probability-radar"]]);
  });

  test("an edition this game or round just unlocked is announced", () => {
    draw(<RadarProgressStripView surface="grade" state={ready(EDITION_1_THIN, 1)} />);
    const strip = get("radar-strip-grade");
    expect(words(strip.querySelector("h2"))).toBe("Edition 1 unlocked");
    expect(words(get("radar-strip-status", strip))).toBe("Your scout report is ready.");
    expect(hrefs(strip)).toEqual([["Read your scout report", "/my-stuff#probability-radar"]]);
    // The bar is already the next edition's.
    expect(words(get("radar-progress-line", strip))).toContain("Edition 2 is 0% unlocked.");
  });

  test.each([
    [{ status: "signed_out" }],
    [{ status: "loading" }],
    [{ status: "error", message: "x", retry: () => {} }],
  ] as [RadarState][])("draws nothing it has not been told (%j)", (state) => {
    draw(<RadarProgressStripView surface="game" state={state} />);
    expect(host.innerHTML).toBe("");
  });

  test("the same parts are there in every state, so nothing below it jumps about", () => {
    const shape = (radar: ProbabilityRadar, unlocked: number | null) => {
      draw(<RadarProgressStripView surface="game" state={ready(radar, unlocked)} />);
      return Array.from(host.querySelectorAll("h2, [data-testid]")).map((el) => el.getAttribute("data-testid") ?? "h2");
    };
    const full = shape(EDITION_2, null);
    expect(full).toContain("radar-progress-bar");
    expect(shape(LOCKED_READER, null)).toEqual(full);
    expect(shape(EDITION_1_THIN, 1)).toEqual(full);
  });
});

describe("the words for a lean", () => {
  test.each([
    [{ points: 14, lean: "high" }, "You guess 14 points high"],
    [{ points: -1, lean: "low" }, "You guess 1 point low"],
    [{ points: 2, lean: "close" }, "Within 2 points of the world's number"],
    [{ points: -1, lean: "close" }, "Within 1 point of the world's number"],
    [{ points: 0, lean: "close" }, "Right on the world's number"],
  ] as const)("%j reads %s", (bucket, expected) => {
    expect(leanWords(bucket)).toBe(expected);
  });

  test("points always carry their sign", () => {
    expect([signedPoints(25), signedPoints(-2), signedPoints(0)]).toEqual(["+25", "\u22122", "0"]);
  });
});

// ── Reading and refreshing ───────────────────────────────────────────────────

function Probe({ refreshKey }: { refreshKey?: number }) {
  const state = useProbabilityRadar({ refreshKey });
  return (
    <div data-testid="probe" data-status={state.status}>
      {state.status === "ready" && `${state.radar.edition?.number ?? "none"}|${state.unlockedNow ?? "no"}`}
      {state.status === "error" && (
        <button type="button" onClick={state.retry}>
          again
        </button>
      )}
    </div>
  );
}

const signedIn = (uid: string) => ({
  isAuthenticated: true,
  isLoading: false,
  user: { uid },
  getToken: async () => `token-of-${uid}`,
});

describe("reading the radar", () => {
  const calls: { method: string; path: string; auth: string | null }[] = [];
  let answers: Record<string, () => Response | Promise<Response>>;
  const json = (body: unknown, status = 200) =>
    ({ ok: status < 400, status, json: async () => body }) as unknown as Response;
  const realFetch = global.fetch;

  beforeEach(() => {
    calls.length = 0;
    answers = {};
    mockAuth.current = signedIn("ann");
    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(String(input), "https://api.example.test").pathname;
      const method = init?.method ?? "GET";
      const headers = new Headers(init?.headers);
      calls.push({ method, path, auth: headers.get("Authorization") });
      const answer = answers[`${method} ${path}`];
      if (!answer) throw new Error(`unexpected ${method} ${path}`);
      return answer();
    }) as unknown as typeof fetch;
  });
  afterEach(() => {
    global.fetch = realFetch;
  });

  const probe = () => get("probe");
  /** What My Stuff hands the card: the account the page has settled on. */
  const ann = { uid: "ann", getToken: async () => "token-of-ann" };
  const settle = async () => {
    for (let i = 0; i < 6; i += 1) await act(async () => {});
  };
  const until = async (check: () => void) => {
    for (let i = 0; i < 40; i += 1) {
      try {
        check();
        return;
      } catch {
        await act(async () => {});
      }
    }
    check();
  };

  test("signed out: no request is made", async () => {
    mockAuth.current = { isAuthenticated: false, isLoading: false, user: null, getToken: async () => null };
    draw(<Probe />);
    expect(probe().dataset.status).toBe("signed_out");
    await settle();
    expect(calls).toEqual([]);
  });

  test("signed in on a page that cannot say who is asking: nothing drawn, nothing asked", async () => {
    mockAuth.current = { isAuthenticated: true, isLoading: false, user: { uid: "ann" } };
    draw(
      <>
        <Probe />
        <ProbabilityRadarCard account={{ uid: "ann" }} />
      </>,
    );
    expect(probe().dataset.status).toBe("signed_out");
    expect(maybe("probability-radar-card")).toBeNull();
    await settle();
    expect(calls).toEqual([]);
  });

  test("the token cannot be had just now: a failed read with another try, not silence", async () => {
    mockAuth.current = { ...signedIn("ann"), getToken: async () => null };
    draw(<Probe />);
    await until(() => expect(probe().dataset.status).toBe("error"));
    expect(calls).toEqual([]);
  });

  test("nothing earned: one read with the person's own token, and no write", async () => {
    answers["GET /api/radar/me"] = () => json(EDITION_2);
    draw(<Probe />);
    await until(() => expect(words(probe())).toBe("2|no"));
    await settle();
    expect(calls).toEqual([{ method: "GET", path: "/api/radar/me", auth: "Bearer token-of-ann" }]);
  });

  test("an edition is earned: the page asks for it once and says it is new", async () => {
    answers["GET /api/radar/me"] = () => json({ ...LOCKED_FRIEND, refresh: true });
    answers["POST /api/radar/me/refresh"] = () => json(EDITION_1_THIN);
    draw(<Probe />);
    await until(() => expect(words(probe())).toBe("1|1"));
    await settle();
    expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual(["GET /api/radar/me", "POST /api/radar/me/refresh"]);
    expect(calls[1].auth).toBe("Bearer token-of-ann");
  });

  test("only the report was owed: no edition is announced", async () => {
    answers["GET /api/radar/me"] = () => json({ ...EDITION_2, refresh: true });
    answers["POST /api/radar/me/refresh"] = () => json(EDITION_2);
    draw(<Probe />);
    await until(() => expect(calls).toHaveLength(2));
    await until(() => expect(words(probe())).toBe("2|no"));
  });

  test("the refresh fails: what was read is still shown", async () => {
    answers["GET /api/radar/me"] = () => json({ ...EDITION_2, refresh: true });
    answers["POST /api/radar/me/refresh"] = () => json({ detail: "x" }, 503);
    draw(<Probe />);
    await until(() => expect(words(probe())).toBe("2|no"));
    expect(calls).toHaveLength(2);
  });

  test("the read fails: an error with a way to try again, never an empty radar", async () => {
    answers["GET /api/radar/me"] = () => json({ detail: "x" }, 503);
    draw(<Probe />);
    await until(() => expect(probe().dataset.status).toBe("error"));
    answers["GET /api/radar/me"] = () => json(EDITION_2);
    click(probe().querySelector("button")!);
    await until(() => expect(words(probe())).toBe("2|no"));
  });

  // Found by the Daily's own tests: their stand-in server answers an address it does
  // not know with a 200 and some other body, and the strip took the results page down.
  test.each([
    ["an empty object", {}],
    ["a list", []],
    ["nothing", null],
    ["some other page's reply", { ok: true, games: [] }],
    ["a radar without its progress", { edition: null, wheelhouse: [], refresh: false }],
    ["an edition without its parts", { ...EDITION_2, edition: { number: 2 } }],
  ])("a 200 that is not a radar (%s) is a failed read, never drawn", async (_name, body) => {
    expect(isRadar(body)).toBe(false);
    answers["GET /api/radar/me"] = () => json(body);
    draw(
      <>
        <Probe />
        <RadarProgressStrip surface="game" />
        <ProbabilityRadarCard account={ann} />
      </>,
    );
    await until(() => expect(probe().dataset.status).toBe("error"));
    expect(maybe("radar-strip-game")).toBeNull();
    expect(get("probability-radar-card").dataset.radarStatus).toBe("error");
    expect(calls.every((c) => c.method === "GET")).toBe(true);
  });

  test("a fault inside the radar never takes down the page it is a guest on", async () => {
    const noise = jest.spyOn(console, "error").mockImplementation(() => {});
    mockAuth.broken = true;
    try {
      const faulty = {
        get uid(): string {
          if (mockAuth.broken) throw new Error("made-up fault inside the radar");
          return "ann";
        },
        getToken: ann.getToken,
      };
      draw(
        <>
          <p data-testid="the-page">the rest of the page</p>
          <RadarProgressStrip surface="game" />
          <ProbabilityRadarCard account={faulty} />
        </>,
      );
      expect(words(get("the-page"))).toBe("the rest of the page");
      expect(maybe("radar-strip-game")).toBeNull();
      // The card says it could not be read, and its button really tries again.
      expect(get("probability-radar-card").dataset.radarStatus).toBe("error");
      mockAuth.broken = false;
      answers["GET /api/radar/me"] = () => json(EDITION_2);
      click(host.querySelector('[role="alert"] button')!);
      await until(() => expect(get("probability-radar-card").dataset.radarStatus).toBe("ready"));
      expect(words(get("radar-edition-badge"))).toBe("Edition 2");
    } finally {
      mockAuth.broken = false;
      noise.mockRestore();
    }
  });

  test("the made-up radars in these tests are real ones by the same check", () => {
    for (const radar of [EDITION_2, EDITION_1_THIN, LOCKED_FRIEND, LOCKED_READER]) expect(isRadar(radar)).toBe(true);
  });

  test("a saved game reads it again, and an edition it unlocked stays announced", async () => {
    answers["GET /api/radar/me"] = () => json(LOCKED_READER);
    draw(<Probe refreshKey={0} />);
    await until(() => expect(words(probe())).toBe("none|no"));
    answers["GET /api/radar/me"] = () => json({ ...LOCKED_READER, refresh: true });
    answers["POST /api/radar/me/refresh"] = () => json(EDITION_1_THIN);
    draw(<Probe refreshKey={1} />);
    await until(() => expect(words(probe())).toBe("1|1"));
    answers["GET /api/radar/me"] = () => json(EDITION_1_THIN);
    draw(<Probe refreshKey={2} />);
    await until(() => expect(calls.filter((c) => c.method === "GET")).toHaveLength(3));
    await settle();
    expect(words(probe())).toBe("1|1");
  });

  test("a failed re-read leaves what is on screen where it is", async () => {
    answers["GET /api/radar/me"] = () => json(EDITION_2);
    draw(<Probe refreshKey={0} />);
    await until(() => expect(words(probe())).toBe("2|no"));
    answers["GET /api/radar/me"] = () => json({ detail: "x" }, 503);
    draw(<Probe refreshKey={1} />);
    await until(() => expect(calls).toHaveLength(2));
    await settle();
    expect(words(probe())).toBe("2|no");
  });

  test("another account never sees the last account's radar, not for one frame", async () => {
    answers["GET /api/radar/me"] = () => json(EDITION_2);
    draw(<Probe />);
    await until(() => expect(words(probe())).toBe("2|no"));
    let release: (r: Response) => void = () => {};
    answers["GET /api/radar/me"] = () => new Promise<Response>((resolve) => (release = resolve));
    mockAuth.current = signedIn("bob");
    draw(<Probe />);
    expect(probe().dataset.status).toBe("loading");
    expect(words(probe())).toBe("");
    await until(() => expect(calls.at(-1)?.auth).toBe("Bearer token-of-bob"));
    await act(async () => release(json(LOCKED_READER)));
    await until(() => expect(words(probe())).toBe("none|no"));
  });
});

// ── Where it is shown, and what it is drawn with ─────────────────────────────

const ROOT = path.resolve(__dirname, "..", "..");
const source = (file: string) => fs.readFileSync(path.join(ROOT, file), "utf8");

describe("where the radar is shown", () => {
  test("My Stuff: the card stands above the teams, for the same account", () => {
    const page = source("app/my-stuff/page.tsx");
    const card = page.indexOf("<ProbabilityRadarCard key={`radar:${principal}`} account={{ uid: principal, getToken }} />");
    const feed = page.indexOf("<MyTeamsFeed key={principal} principal={principal} />");
    expect(card).toBeGreaterThan(-1);
    expect(feed).toBeGreaterThan(card);
  });

  test.each([
    ["app/guess/ChanceGame.tsx", 'surface="game"'],
    ["app/guess/showdown/page.tsx", 'surface="game"'],
    ["components/grade/FriendsRound.tsx", 'surface="grade"'],
  ])("%s shows the strip on its finish screen", (file, surface) => {
    const text = source(file);
    expect(text).toContain('import RadarProgressStrip from "@/components/radar/RadarProgressStrip";');
    expect(text).toContain("<RadarProgressStrip");
    expect(text).toContain(surface);
  });
});

describe("when the strip is shown after a game", () => {
  test("the Daily waits until this day's game is in the saved record", () => {
    // Before that, the server has not counted the game, and the bar would tell
    // somebody who has just finished the Daily to go and finish the Daily.
    const text = source("app/guess/ChanceGame.tsx").replace(/\s+/g, " ");
    expect(text).toContain(
      "myStats?.recent_plays?.some((play) => play.day === pack.id) && ( <RadarProgressStrip surface=\"game\"",
    );
  });

  test("Showdown reads again after each round saved to the account", () => {
    const text = source("app/guess/showdown/page.tsx").replace(/\s+/g, " ");
    expect(text).toContain('phase === "final" && auth?.isAuthenticated && ( <RadarProgressStrip surface="game" refreshKey={savedRounds} />');
    expect(text.match(/setSavedRounds\(\(n\) => n \+ 1\)/g)).toHaveLength(3);
  });
});

describe("the words on the new pieces", () => {
  // The hosted build checks the built website against these rules. This checks the
  // same rules here, without a build: my first draft's "See what it will show" broke
  // the rule against saying what a section WILL do.
  test("break none of the site's copy rules", () => {
    const bans = [...ALL_COPY_BANS, ...FUTURE_PROMISE_BANS];
    const hits: string[] = [];
    for (const name of ["RadarBits.tsx", "RadarProgressStrip.tsx", "ProbabilityRadarCard.tsx"]) {
      const text = source(path.join("components", "radar", name));
      const runs = [...text.matchAll(/"([^"\n]{6,})"|>\s*([^<>{}\n]{6,})\s*<|`([^`\n]{6,})`/g)].map(
        (m) => m[1] ?? m[2] ?? m[3],
      );
      expect(runs.length).toBeGreaterThan(5);
      for (const run of runs) if (findBannedCopy(run, bans).length > 0) hits.push(`${name}: ${run}`);
    }
    expect(hits).toEqual([]);
    // The check is awake: the sentence that failed in the hosted build fails here too.
    expect(findBannedCopy("See what it will show", bans).length).toBeGreaterThan(0);
  });
});

describe("light mode tokens only", () => {
  const files = ["RadarBits.tsx", "RadarProgressStrip.tsx", "ProbabilityRadarCard.tsx"].map((name) =>
    source(path.join("components", "radar", name)),
  );

  test("no dark classes, no hex or rgb colors, no raw palette classes", () => {
    for (const text of files) {
      expect(text).not.toMatch(/\bdark:/);
      // A color written out as hex (an issue number has five digits and is not one).
      expect(text).not.toMatch(/#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\b/);
      expect(text).not.toMatch(/\brgba?\(/);
      expect(text).not.toMatch(
        /\b(?:bg|text|border|fill|stroke|ring|from|to|via)-(?:gray|slate|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose|white|black)(?:-\d{2,3})?\b/,
      );
    }
  });

  test("every color class is one of the site's tokens", () => {
    const allowed = /^(?:bg|text|border|fill)-(?:surface-(?:card|elevated|border|deep)|text-(?:primary|secondary|secondary-strong|muted|inverse)|accent-(?:brand|futures|warning)|kit-(?:accent|track))$/;
    const colorish = /\b(?:bg|border|fill)-[a-z]+-[a-z-]+\b|\btext-(?:text|accent|kit|surface)-[a-z-]+\b/g;
    for (const text of files) {
      for (const found of text.match(colorish) ?? []) {
        expect(found).toMatch(allowed);
      }
    }
  });
});
