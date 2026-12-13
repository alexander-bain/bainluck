// /guess/start, /guess/rodeo and /guess/showdown (#14919) — CARDS AND WORDS A
// FIRST-TIME READER CANNOT TRIP ON.
//
// The Checker read all 75 starter cards and every line on the three pages
// before strangers were sent to them. What it found, and what is pinned here so
// the same kind of thing cannot come back:
//   1. A card that names a month names its year; a title game names its
//      edition; "this year" is never printed. A card taken out stays out.
//   2. A page that counts plays does not say that nothing leaves the device.
//      It says what stays (names, guesses, runs) and that plays are counted.
//   3. "Ten new cards" is true: a second round deals cards the table has not
//      seen, and the button stops saying "new" when the bank has run short.
//   4. A miss carries its unit, and the front door says what a handicap is.
//   5. The lines under the handicap use plain words, not a bettor's.
//
// The pages are mounted and tapped where the fault lived between two pieces of
// state (a second round; a line that changes with the number of cards played).

import { minimalDom } from "../helpers/minimalDom";
import fs from "fs";
import path from "path";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import RodeoPage from "@/app/guess/rodeo/page";
import ShowdownPage from "@/app/guess/showdown/page";
import StartPage from "@/app/guess/start/StartPageClient";
import { ALL_COPY_BANS, findBannedCopy } from "@/lib/copyBans";
import { insightLines, MIN_CARDS_FOR_A_LEAN, MIN_CARDS_FOR_A_LINE, type RodeoPlay, type RodeoTopic } from "@/lib/guess/rodeo";
import { pacificTodayPackId } from "@/lib/guess/storage";
import { RODEO_BANK } from "@/lib/guess/rodeoBank";
import { saveRodeo } from "@/lib/guess/rodeoStorage";
import { dealRound, SHOWDOWN_CARDS, unseenCount } from "@/lib/guess/showdown";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/lib/guess/analytics");

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

type DomNode = {
  tagName?: string;
  textContent: string;
  childNodes: DomNode[];
  parentNode?: { removeChild?: (node: DomNode) => void } | null;
  [extra: string]: unknown;
};

type MinimalDocument = {
  createElement: (tag: string) => DomNode;
  body: { appendChild: (node: DomNode) => void };
};

const minimalDoc = minimalDom.document as unknown as MinimalDocument;

const store = new Map<string, string>();
const localStorageShim = {
  getItem: (k: string) => (store.has(k) ? (store.get(k) as string) : null),
  setItem: (k: string, v: string) => {
    store.set(k, String(v));
  },
  removeItem: (k: string) => {
    store.delete(k);
  },
  clear: () => {
    store.clear();
  },
};

const win = (globalThis as unknown as { window?: Record<string, unknown> }).window ?? {};
Object.assign(win, { localStorage: localStorageShim, scrollTo: jest.fn() });
(globalThis as unknown as { window: Record<string, unknown> }).window = win;
(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function walk(node: DomNode): DomNode[] {
  return [node, ...node.childNodes.flatMap((child) => walk(child))];
}

function byTestId(container: DomNode, testId: string): DomNode | undefined {
  return walk(container).find((node) => node["data-testid"] === testId);
}

async function settle(rounds = 3): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

async function tap(container: DomNode, testId: string): Promise<void> {
  const node = byTestId(container, testId);
  expect({ testId, found: node !== undefined }).toEqual({ testId, found: true });
  const propsKey = Object.keys(node as DomNode).find((k) => k.startsWith("__reactProps$"));
  const onClick = propsKey ? ((node as DomNode)[propsKey] as { onClick?: () => void }).onClick : undefined;
  expect({ testId, tappable: typeof onClick }).toEqual({ testId, tappable: "function" });
  await act(async () => {
    onClick?.();
  });
  await settle();
}

let host: DomNode;
let root: Root | null = null;

async function mount(page: React.ReactElement, before?: () => void): Promise<void> {
  localStorageShim.clear();
  before?.();
  host = minimalDoc.createElement("div");
  minimalDoc.body.appendChild(host);
  await act(async () => {
    root = createRoot(host as unknown as Element);
    root.render(page);
  });
  await settle();
}

afterEach(async () => {
  if (root) {
    await act(async () => {
      root?.unmount();
    });
    root = null;
  }
  host?.parentNode?.removeChild?.(host);
});

const FRONTEND = path.resolve(__dirname, "../..");
const read = (relative: string) => fs.readFileSync(path.join(FRONTEND, relative), "utf8");

const MONTH =
  /\b(January|February|March|April|May|June|July|August|September|October|November|December)\b/;
const YEAR = /\b20\d\d\b/;

describe("the starter bank, after every card was read", () => {
  it("names the year on every card that names a month", () => {
    for (const card of RODEO_BANK) {
      if (!MONTH.test(card.prompt)) continue;
      expect({ id: card.id, prompt: card.prompt, hasYear: YEAR.test(card.prompt) }).toEqual({
        id: card.id,
        prompt: card.prompt,
        hasYear: true,
      });
    }
    // Of the four that were written without one, the one still in the bank, by id: a test file does not spell
    // a calendar date of its own (`wallClockDatedFixtures14091` holds that).
    for (const id of ["r068"]) {
      const card = RODEO_BANK.find((c) => c.id === id);
      expect({ id, namesMonth: card !== undefined && MONTH.test(card.prompt), hasYear: card !== undefined && YEAR.test(card.prompt) }).toEqual({
        id,
        namesMonth: true,
        hasYear: true,
      });
    }
  });

  it("never dates a card from where the reader stands: no \"this year\", \"this season\" or \"this month\"", () => {
    for (const card of RODEO_BANK) {
      expect({ id: card.id, relative: /\bthis (year|season|month|week)\b/i.test(`${card.prompt} ${card.sub}`) }).toEqual({
        id: card.id,
        relative: false,
      });
    }
  });

  it("names the edition of a title game, and the season of a league table", () => {
    const superBowl = RODEO_BANK.filter((c) => /win.*Super Bowl/.test(c.prompt));
    expect(superBowl.length).toBeGreaterThanOrEqual(1);
    for (const card of superBowl) {
      expect({ id: card.id, edition: /Super Bowl [LXVI]+\b/.test(card.prompt) }).toEqual({ id: card.id, edition: true });
    }
    // The league-phase cards came out with the owner's rating; the rule stays for any that come back.
    const leaguePhase = RODEO_BANK.filter((c) => /league phase/.test(c.prompt));
    for (const card of leaguePhase) {
      expect({ id: card.id, season: /2026-27 season/.test(card.sub) }).toEqual({ id: card.id, season: true });
    }
  });

  it("keeps a card that was taken out, out: an id is never used twice", () => {
    const takenOut = [
      "r056", "r058", "r060", // before the first merge
      "r020", "r021", "r033", "r036", "r052", "r053", "r059", "r067", "r069", "r074", // after the read
      // rated so-so or bad by the owner (#14971, Call 189)
      "r001", "r002", "r004", "r005", "r006", "r007", "r008", "r009", "r010", "r011", "r012",
      "r013", "r014", "r015", "r016", "r017", "r018", "r019", "r022", "r023", "r024", "r026",
      "r027", "r028", "r035", "r037", "r039", "r042", "r064", "r070", "r071", "r073", "r077",
    ];
    const ids = new Set(RODEO_BANK.map((c) => c.id));
    for (const id of takenOut) expect({ id, dealt: ids.has(id) }).toEqual({ id, dealt: false });
    expect(RODEO_BANK).toHaveLength(32);
  });

  it("still passes the site's copy bans on every card", () => {
    for (const card of RODEO_BANK) {
      expect({ id: card.id, hits: findBannedCopy(`${card.prompt}. ${card.sub}.`, ALL_COPY_BANS) }).toEqual({ id: card.id, hits: [] });
    }
  });
});

describe("a page of the game omits data-location footnotes (Call 268)", () => {
  // Call 268 replaces Call 267: Rodeo and Showdown remove the storage and
  // anonymous-counting footnote sentences rather than claiming where data stays.
  const pagesThatCount = ["app/guess/rodeo/page.tsx", "app/guess/showdown/page.tsx", "app/guess/start/StartPageClient.tsx"].filter((file) =>
    /from "@\/lib\/guess\/analytics"/.test(read(file)),
  );

  it("covers the Rodeo and Showdown, which both count", () => {
    expect(pagesThatCount).toEqual(expect.arrayContaining(["app/guess/rodeo/page.tsx", "app/guess/showdown/page.tsx"]));
  });

  it("never prints that nothing leaves the device on a page that counts", () => {
    for (const file of pagesThatCount) {
      const code = read(file);
      expect({ file, saysNothingLeaves: /nothing (here )?leaves (this|the|your) device/i.test(code.replace(/^\s*\/\/.*$/gm, "")) }).toEqual({
        file,
        saysNothingLeaves: false,
      });
    }
  });

  it("the Rodeo omits the storage and counting sentences", async () => {
    await mount(<RodeoPage />);
    expect(host.textContent).not.toContain("with no account");
    expect(host.textContent).not.toContain("saved on this device");
    expect(host.textContent).not.toContain("stay on this device");
    expect(host.textContent).not.toContain("Plays are counted with no name on them.");
  });

  it("Showdown omits the storage and counting sentences", async () => {
    await mount(<ShowdownPage />);
    expect(host.textContent).not.toContain("stay on this device");
    expect(host.textContent).not.toContain("saved on this device");
    expect(host.textContent).not.toContain("Games are counted with no name on them.");
  });
});

describe("Showdown: ten new cards means ten new cards", () => {
  const ids = RODEO_BANK.map((c) => c.id);

  it("deals a round from the cards the table has not seen, for as long as there are ten", () => {
    const first = dealRound(ids, []).map((i) => ids[i]);
    expect(new Set(first).size).toBe(SHOWDOWN_CARDS);
    const second = dealRound(ids, first).map((i) => ids[i]);
    expect(second.filter((id) => first.includes(id))).toEqual([]);
    expect(unseenCount(ids, [...first, ...second])).toBe(ids.length - 2 * SHOWDOWN_CARDS);
  });

  it("when fewer than ten are left unseen, deals those first and fills from the rest", () => {
    const unseen = ids.slice(0, 4);
    const seen = ids.slice(4);
    const round = dealRound(ids, seen).map((i) => ids[i]);
    expect(round).toHaveLength(SHOWDOWN_CARDS);
    expect([...round.slice(0, 4)].sort()).toEqual([...unseen].sort());
    expect(unseenCount(ids, seen)).toBe(4);
  });

  it("the button says \"new\" only while that is true", () => {
    const code = read("app/guess/showdown/page.tsx");
    expect(code).toContain('unseenCount(bankIds, seen) >= SHOWDOWN_CARDS ? "Same players, ten new cards" : "Same players, ten more cards"');
    // The round is dealt through the one function that knows what was seen.
    expect(code).toContain("dealRound(bankIds, seen)");
    expect(code).not.toMatch(/dealOrder\(/);
  });

  it("played twice in a row on the real page, the second ten share no card with the first", async () => {
    await mount(<ShowdownPage />);
    const cardOnScreen = (): string => {
      const text = byTestId(host, "showdown-card")?.textContent ?? "";
      const matches = RODEO_BANK.filter((c) => text.includes(c.prompt));
      expect({ text: text.slice(0, 60), matches: matches.length }).toEqual({ text: text.slice(0, 60), matches: 1 });
      return matches[0].id;
    };
    const playRound = async (): Promise<string[]> => {
      const dealt: string[] = [];
      for (let card = 0; card < SHOWDOWN_CARDS; card += 1) {
        dealt.push(cardOnScreen());
        await tap(host, "showdown-show");
        await tap(host, "showdown-next");
      }
      return dealt;
    };

    await tap(host, "showdown-start");
    const first = await playRound();
    expect(byTestId(host, "showdown-again")?.textContent).toBe("Same players, ten new cards");
    // The board names its number: cards won, said in the header (743: A).
    expect(host.textContent).toContain("Cards");

    await tap(host, "showdown-again");
    const second = await playRound();
    expect(new Set([...first, ...second]).size).toBe(2 * SHOWDOWN_CARDS);
  }, 15_000);
});

describe("a miss carries its unit, and the front door says what a handicap is", () => {
  it("the front door's Rodeo row says 20 points and what the handicap is", async () => {
    // 674: A: the other games appear once this device has finished today's game.
    const today = pacificTodayPackId();
    await mount(<StartPage />, () => {
      localStorageShim.setItem(`bainluck_guess_v1:${today}`, JSON.stringify({ packId: today, phase: "results" }));
    });
    const row = byTestId(host, "start-way-rodeo")?.textContent ?? "";
    expect(row).toContain("Stay within 20 points of the world's number");
    expect(row).toContain("Your handicap is your average miss: lower is better.");
  });

  it("the Rodeo says points in its rule and in its verdict, and names what starting over clears", async () => {
    await mount(<RodeoPage />);
    expect(host.textContent).toContain("Stay within 20 points of what the world thinks");
    await tap(host, "rodeo-lock");
    expect(byTestId(host, "rodeo-verdict")?.textContent).toMatch(/^(Safe\. )?Off by \d+ points?\./);
    expect(byTestId(host, "rodeo-start-over")?.textContent).toBe("Start over: clear my runs and handicap");
  });

  it("the Rodeo's share words carry the unit too", () => {
    expect(read("app/guess/rodeo/layout.tsx")).toContain("Stay within 20 points of what the world thinks");
  });
});

describe("the lines under the handicap", () => {
  const play = (topic: RodeoTopic, answer: number, guess: number): RodeoPlay => ({ cardId: `t-${topic}-${answer}-${guess}`, topic, answer, guess });

  it("promises a line only when it can keep the promise, matches the app wording, and lock leaves saving to the effect", async () => {
    await mount(<RodeoPage />);
    await tap(host, "rodeo-lock");
    const earlyLine = byTestId(host, "rodeo-no-insight")?.textContent;
    expect(earlyLine).toBe(`Tips can start after ${MIN_CARDS_FOR_A_LINE} similar cards.`);
    const swiftCopy = fs.readFileSync(
      path.join(__dirname, "../../../ios/Bain Luck/Bain Luck/Utilities/RodeoCopy14973.swift"),
      "utf8",
    );
    expect(swiftCopy).toContain('Tips can start after \\(RodeoRules14919.minCardsForALine) similar cards.');

    // Still shows the early line at four plays when no tip can exist yet (< MIN_CARDS_FOR_A_LEAN).
    const fourPlays: RodeoPlay[] = [30, 40, 50, 60].map((answer) => play("Sports", answer, answer));
    await mount(<RodeoPage />, () => saveRodeo({ plays: fourPlays, best: 4 }));
    expect(byTestId(host, "rodeo-no-insight")?.textContent).toBe(earlyLine);

    const pageSource = read("app/guess/rodeo/page.tsx");
    const lockMatch = pageSource.match(/const lock = useCallback\(\(\) => \{[\s\S]*?\n  \}, \[/);
    expect(lockMatch).not.toBeNull();
    expect(lockMatch![0]).not.toContain("saveRodeo(");
  });

  it("with enough cards and nothing worth a sentence, says that, and does not repeat the promise", async () => {
    // Five cards in one topic, each guessed exactly: no lean, no second topic.
    const even: RodeoPlay[] = [30, 40, 50, 60, 70].map((answer) => play("Sports", answer, answer));
    expect(even).toHaveLength(MIN_CARDS_FOR_A_LEAN);
    expect(insightLines(even)).toEqual([]);
    await mount(<RodeoPage />, () => saveRodeo({ plays: even, best: 5 }));
    expect(byTestId(host, "rodeo-insights")).toBeUndefined();
    expect(byTestId(host, "rodeo-no-insight")?.textContent).toBe(
      "Nothing stands out yet. Keep playing and this card says so when something does.",
    );
  });

  it("says a lean in plain words, not a bettor's", () => {
    const high = insightLines(Array.from({ length: 3 }, () => play("Sports", 10, 40)));
    expect(high).toContain("You overrate unlikely things: when the world gives 20% or less, you guess 30.0 points too high.");
    const low = insightLines(Array.from({ length: 3 }, () => play("Sports", 90, 60)));
    expect(low).toContain("You underrate likely things: when the world gives 80% or more, you guess 30.0 points too low.");
    for (const line of [...high, ...low]) {
      expect({ line, bettorsWord: /long shot|favorite|underdog|sure thing/i.test(line) }).toEqual({ line, bettorsWord: false });
      expect(findBannedCopy(line, ALL_COPY_BANS)).toEqual([]);
    }
  });
});
