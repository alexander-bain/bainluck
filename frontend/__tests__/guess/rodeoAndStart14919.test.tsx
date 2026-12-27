// /guess/rodeo and /guess/start (#14919) — THE RODEO AND THE FRONT DOOR.
//
// What is pinned here:
//   1. The Rodeo's rules as the owner set them: within 20 is safe, the edge
//      included; the window never tightens; the handicap is the average miss
//      over the last 20 cards; the lines it says need enough cards behind them.
//   2. The starter bank is fit to show: every percent is 1 to 99, no card twice,
//      every card's words pass the site's copy bans.
//   3. The two new pages keep the promises `guessPage.test.tsx` holds /guess to.
//      That file scans only the files directly under `app/guess`, so pages in a
//      folder below it would otherwise be held to nothing.
//   4. The front door is one door: a first visit prints one thing to do, the
//      ruled sentence that says this is not betting, and neither other game.

import fs from "fs";
import path from "path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import RodeoPage from "@/app/guess/rodeo/page";
import ShowdownPage from "@/app/guess/showdown/page";
import StartPage from "@/app/guess/start/StartPageClient";
import { ALL_COPY_BANS, findBannedCopy, visibleTextFromHtml } from "@/lib/copyBans";
import {
  byRange,
  byTopic,
  currentRun,
  dealOrder,
  dealUnplayedFirst,
  handicap,
  HANDICAP_CARDS,
  insightLines,
  isSafe,
  leanOf,
  missOf,
  rangeOf,
  resumeRodeo,
  RODEO_TOPICS,
  RODEO_WINDOW,
  type RodeoPlay,
  type RodeoTopic,
} from "@/lib/guess/rodeo";
import { RODEO_BANK, RODEO_BANK_READ } from "@/lib/guess/rodeoBank";
import {
  averageMiss,
  luckPool,
  PURE_LUCK,
  type Seat,
  seatName,
  SHOWDOWN_CARDS,
  shownChance,
  standingsByAverage,
  winChances,
  winners,
} from "@/lib/guess/showdown";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children, prefetch: _prefetch, ...rest }: { href: string; children: React.ReactNode; prefetch?: boolean }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

const ROOT = path.join(__dirname, "..", "..");
const read = (rel: string) => fs.readFileSync(path.join(ROOT, rel), "utf8");

function stripComments(source: string): string {
  return source
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .split("\n")
    .map((line) => line.replace(/(^|\s)\/\/.*$/, ""))
    .join("\n");
}

const NEW_PAGE_FILES = [
  "app/guess/rodeo/layout.tsx",
  "app/guess/rodeo/page.tsx",
  "app/guess/RodeoGame.tsx",
  "app/guess/start/layout.tsx",
  "app/guess/start/KnownForRodeoEntrance.tsx",
  "app/guess/start/StartPageClient.tsx",
  "app/guess/showdown/layout.tsx",
  "app/guess/showdown/page.tsx",
  "app/guess/ShowdownGame.tsx",
  "app/guess/known-for-rodeo/page.tsx",
  "app/guess/known-for-rodeo/KnownForRodeo.tsx",
];
const NEW_LIB_FILES = ["lib/guess/rodeo.ts", "lib/guess/rodeoBank.ts", "lib/guess/rodeoStorage.ts", "lib/guess/showdown.ts"];
const NOT_BETTING = "Nothing to bet, nothing to buy. Just a fun quiz.";

function play(topic: RodeoTopic, answer: number, guess: number, cardId = "t"): RodeoPlay {
  return { cardId, topic, answer, guess };
}

describe("the Rodeo's rules", () => {
  it("is safe within 20, the edge included, and out one point past it", () => {
    expect(RODEO_WINDOW).toBe(20);
    expect(isSafe(missOf(play("Sports", 40, 60)))).toBe(true);
    expect(isSafe(missOf(play("Sports", 40, 20)))).toBe(true);
    expect(isSafe(missOf(play("Sports", 40, 61)))).toBe(false);
    expect(isSafe(missOf(play("Sports", 40, 19)))).toBe(false);
  });

  it("keeps one window for every card: nothing in the rules reads the length of the run", () => {
    // The owner's correction: the cards do not get harder. A second window, or
    // a function of the run, would be the regression.
    const code = stripComments(read("lib/guess/rodeo.ts"));
    expect(code.match(/RODEO_WINDOW = \d+/g)).toEqual(["RODEO_WINDOW = 20"]);
    expect(/isSafe\([^)]*,/.test(code)).toBe(false);
  });

  it("reads the handicap from the last 20 cards and nothing older", () => {
    expect(handicap([])).toBeNull();
    const old = Array.from({ length: 5 }, () => play("Sports", 50, 99));
    const recent = Array.from({ length: HANDICAP_CARDS }, () => play("Sports", 50, 60));
    expect(handicap([...old, ...recent])).toBe(10);
    expect(handicap([play("Sports", 30, 37)])).toBe(7);
  });

  it("counts the run back from the last card to the first one outside the window", () => {
    expect(currentRun([])).toBe(0);
    expect(currentRun([play("Sports", 50, 55), play("Sports", 50, 90), play("Sports", 50, 45), play("Sports", 50, 70)])).toBe(2);
    expect(currentRun([play("Sports", 50, 55), play("Sports", 50, 90)])).toBe(0);
  });

  it("lists topics with the one costing the most first", () => {
    const lines = byTopic([
      play("Sports", 50, 55),
      play("Sports", 50, 57),
      play("World and money", 50, 80),
      play("Space and tech", 50, 62),
    ]);
    expect(lines.map((l) => l.topic)).toEqual(["World and money", "Space and tech", "Sports"]);
    expect(lines[2]).toEqual({ topic: "Sports", cards: 2, averageMiss: 6 });
  });

  it("names a lean only with enough cards and enough of a lean", () => {
    const high = Array.from({ length: 5 }, () => play("Sports", 30, 45));
    expect(leanOf(high.slice(0, 4))).toBeNull();
    expect(leanOf(high)).toEqual({ lean: "high", by: 15, cards: 5 });
    const even = [play("Sports", 30, 45), play("Sports", 30, 15), play("Sports", 30, 33), play("Sports", 30, 27), play("Sports", 30, 30)];
    expect(leanOf(even)).toBeNull();
    expect(leanOf(Array.from({ length: 6 }, () => play("Sports", 70, 60)))?.lean).toBe("low");
  });

  it("sorts a card into long shots, toss-ups and favorites by the world's number", () => {
    expect([rangeOf(20), rangeOf(21), rangeOf(79), rangeOf(80)]).toEqual(["long shots", "toss-ups", "toss-ups", "favorites"]);
    const lines = byRange([play("Sports", 10, 30), play("Sports", 12, 40), play("Sports", 90, 70)]);
    expect(lines.find((l) => l.range === "long shots")).toEqual({ range: "long shots", cards: 2, averageMiss: 24, signed: 24 });
    expect(lines.find((l) => l.range === "favorites")?.signed).toBe(-20);
  });

  it("says nothing until there are cards behind a sentence, then says the useful things first", () => {
    expect(insightLines([play("Sports", 50, 60)])).toEqual([]);
    const plays = [
      ...Array.from({ length: 3 }, () => play("Sports", 40, 45)),
      ...Array.from({ length: 3 }, () => play("World and money", 10, 40)),
    ];
    const lines = insightLines(plays);
    expect(lines[0]).toBe("Your best topic is Sports: off by 5.0 on average over 3 cards.");
    expect(lines[1]).toBe("World and money costs you the most: off by 30.0 on average over 3 cards.");
    expect(lines).toContain("You guess high: 17.5 points over the world on average. Try sliding a little lower.");
    expect(lines).toContain("You overrate unlikely things: when the world gives 20% or less, you guess 30.0 points too high.");
    for (const line of lines) expect(findBannedCopy(line, ALL_COPY_BANS)).toEqual([]);
  });

  it("keeps the run through a reload, and deals what a person has not played first", () => {
    let seed = 11;
    const random = () => {
      seed = (seed * 16807) % 2147483647;
      return seed / 2147483647;
    };
    const ids = RODEO_BANK.map((c) => c.id);
    const cardPlay = (index: number, guess: number): RodeoPlay => ({
      cardId: RODEO_BANK[index].id,
      topic: RODEO_BANK[index].topic,
      answer: RODEO_BANK[index].answer,
      guess,
    });
    // Outside the window on one card, then inside it on three: a run of three.
    const far = (index: number) => (RODEO_BANK[index].answer > 50 ? 1 : 99);
    const plays = [cardPlay(4, far(4)), cardPlay(9, RODEO_BANK[9].answer), cardPlay(2, RODEO_BANK[2].answer), cardPlay(30, RODEO_BANK[30].answer)];
    const resumed = resumeRodeo(plays, 3, ids, random);
    expect(resumed.run).toBe(3);
    expect(resumed.best).toBe(3);
    // Every card once, the four played ones last.
    expect([...resumed.order].sort((a, b) => a - b)).toEqual(ids.map((_, i) => i));
    expect([...resumed.order.slice(-4)].sort((a, b) => a - b)).toEqual([2, 4, 9, 30]);
    expect(resumed.order.slice(0, -4).some((i) => [2, 4, 9, 30].includes(i))).toBe(false);
    // A best run the device lost is never shown below the run a person is on.
    expect(resumeRodeo(plays, 0, ids, random).best).toBe(3);
    // Nothing remembered: no run, and the whole bank in some order.
    const fresh = resumeRodeo([], 0, ids, random);
    expect(fresh.run).toBe(0);
    expect(fresh.order).toHaveLength(ids.length);
    // With every card played the order is still every card once.
    const all = dealUnplayedFirst(ids, ids, random);
    expect([...all].sort((a, b) => a - b)).toEqual(ids.map((_, i) => i));
  });

  it("the page picks a game back up through that one function, so a reload cannot drop the run", () => {
    const page = stripComments(read("app/guess/RodeoGame.tsx"));
    const effect = page.slice(page.indexOf("loadRodeo()"), page.indexOf("}, []);"));
    expect(effect).toContain("resumeRodeo(");
    expect(effect).toContain("setRun(resumed.run)");
    expect(effect).toContain("setOrder(resumed.order)");
  });

  it("deals every card once before any card twice", () => {
    let seed = 7;
    const random = () => {
      seed = (seed * 16807) % 2147483647;
      return seed / 2147483647;
    };
    const order = dealOrder(RODEO_BANK.length, random);
    expect([...order].sort((a, b) => a - b)).toEqual(RODEO_BANK.map((_, i) => i));
  });
});

describe("the starter bank", () => {
  it("holds enough cards for three Showdown rounds with no card twice, each once, on the game's topics", () => {
    // The bank is what the page deals only when the served cards cannot be had.
    // After the owner's rating (#14971, Call 189) it keeps the cards rated good,
    // so it no longer holds ten of every topic: three rounds of ten is the floor.
    expect(RODEO_BANK.length).toBeGreaterThanOrEqual(30);
    expect(new Set(RODEO_BANK.map((c) => c.id)).size).toBe(RODEO_BANK.length);
    expect(new Set(RODEO_BANK.map((c) => c.prompt)).size).toBe(RODEO_BANK.length);
    for (const card of RODEO_BANK) {
      expect({ id: card.id, knownTopic: RODEO_TOPICS.includes(card.topic) }).toEqual({ id: card.id, knownTopic: true });
    }
  });

  it("never prints 0% or 100% for an open market", () => {
    for (const card of RODEO_BANK) {
      expect({ id: card.id, ok: Number.isInteger(card.answer) && card.answer >= 1 && card.answer <= 99 }).toEqual({ id: card.id, ok: true });
    }
  });

  it("says when its numbers were read, in Pacific Time", () => {
    expect(RODEO_BANK_READ).toMatch(/ PT on /);
  });

  it("passes the site's copy bans on every card", () => {
    for (const card of RODEO_BANK) {
      expect({ id: card.id, hits: findBannedCopy(`${card.prompt}. ${card.sub}.`, ALL_COPY_BANS) }).toEqual({ id: card.id, hits: [] });
    }
  });
});

describe("the two new pages keep /guess's promises", () => {
  it("are unlisted, each with its own canonical address", async () => {
    const rodeo = (await import("@/app/guess/rodeo/layout")).metadata;
    const start = (await import("@/app/guess/start/layout")).metadata;
    const showdown = (await import("@/app/guess/showdown/layout")).metadata;
    expect(showdown.robots).toEqual({ index: false, follow: false });
    expect(showdown.alternates).toEqual({ canonical: "/guess/showdown" });
    expect(rodeo.robots).toEqual({ index: false, follow: false });
    expect(start.robots).toEqual({ index: false, follow: false });
    expect(rodeo.alternates).toEqual({ canonical: "/guess/rodeo" });
    expect(start.alternates).toEqual({ canonical: "/guess/start" });
  });

  it("each says it is itself when its link is sent, never the daily game (`shareUnfurl` reads the built page)", async () => {
    // Next hands a child its parent's `openGraph` whole when the child declares
    // none, so a page that set only its canonical shared as /guess. The built
    // pages are read by `shareUnfurl.test.ts`; this reads the declaration, so
    // the fault shows without a build.
    const parent = (await import("@/app/guess/layout")).metadata;
    const pages = [
      ["/guess/rodeo", "rodeo", "layout"],
      ["/guess/start", "start", "layout"],
      ["/guess/showdown", "showdown", "layout"],
      ["/guess/known-for-rodeo", "known-for-rodeo", "page"],
    ] as const;
    for (const [route, folder, entry] of pages) {
      const metadata = (await import(`@/app/guess/${folder}/${entry}`)).metadata;
      const og = metadata.openGraph as { url?: string; title?: string; images?: Array<{ url: string }> };
      const twitter = metadata.twitter as { card?: string; images?: string[] };
      expect({ route, url: og?.url }).toEqual({ route, url: route });
      expect({ route, canonical: metadata.alternates?.canonical }).toEqual({ route, canonical: route });
      expect({ route, image: og?.images?.[0]?.url }).toEqual({ route, image: "/guess/opengraph-image" });
      expect({ route, card: twitter?.card, image: twitter?.images?.[0] }).toEqual({
        route,
        card: "summary_large_image",
        image: "/guess/opengraph-image",
      });
      expect(og?.url).not.toBe((parent.openGraph as { url?: string }).url);
      expect(findBannedCopy(`${og?.title}. ${metadata.description}`, ALL_COPY_BANS)).toEqual([]);
    }
    // The share rewrite keeps the public /guess URL and provides its own
    // request-specific metadata in the page. The three play pages above
    // have a canonical address of their own.
    const shared = await import("@/app/guess/shared/page");
    expect(typeof shared.generateMetadata).toBe("function");
    const folders = fs
      .readdirSync(path.join(ROOT, "app/guess"), { withFileTypes: true })
      .filter((d) => d.isDirectory() && fs.existsSync(path.join(ROOT, "app/guess", d.name, "page.tsx")))
      .map((d) => d.name)
      .sort();
    expect(folders).toEqual([...pages.map(([, folder]) => folder), "shared"].sort());
  });

  it("call the three GA4 hooks above their first return, in page.tsx itself (`ga4HookCompliance` reads that file)", () => {
    for (const file of [
      "app/guess/rodeo/page.tsx",
      "app/guess/start/StartPageClient.tsx",
      "app/guess/showdown/page.tsx",
      "app/guess/known-for-rodeo/KnownForRodeo.tsx",
    ]) {
      const code = stripComments(read(file));
      const body = code.slice(code.indexOf("export default function"));
      const firstReturn = body.indexOf("return");
      for (const hook of ["usePageTracking(", "useScrollDepth(", "useEngagementTime("]) {
        const at = body.indexOf(hook);
        expect({ file, hook, found: at > 0, aboveReturn: at < firstReturn }).toEqual({ file, hook, found: true, aboveReturn: true });
      }
      expect(body.match(/pageType: "guess"/g)?.length).toBe(3);
    }
  });

  it("follow the design system and stay off the network and the held-back surfaces", () => {
    const heldBack = ["DailyChallengeCard", "GuessCard", "ResolutionCard", "ResolutionGroup", "ChallengeModal"];
    const routes = ["/daily", "/challenge", "/discover/stats", "/discover/scorecard", "/play"];
    for (const file of [...NEW_PAGE_FILES, ...NEW_LIB_FILES]) {
      const code = stripComments(read(file));
      expect({ file, dark: /\bdark:/.test(code) }).toEqual({ file, dark: false });
      expect({ file, hex: /#[0-9a-fA-F]{3,8}\b/.test(code) }).toEqual({ file, hex: false });
      expect({ file, rgb: /\brgba?\(|\bhsla?\(/.test(code) }).toEqual({ file, rgb: false });
      expect({ file, main: /<main\b/.test(code) }).toEqual({ file, main: false });
      expect({ file, tall: /min-h-screen/.test(code) }).toEqual({ file, tall: false });
      expect({ file, net: /\bfetch\(|XMLHttpRequest|sendBeacon|WebSocket|\/api\//.test(code) }).toEqual({ file, net: false });
      expect({ file, url: /https?:\/\//.test(code) }).toEqual({ file, url: false });
      // A colour class that names no token draws nothing, and nothing fails: the
      // first draft of these pages wrote `accent-success`, which Tailwind does
      // not define, and a verdict came out in the body colour.
      const accents = Array.from(code.matchAll(/\b(?:text|bg|border|accent)-accent-([a-z]+)\b/g), (m) => m[1]);
      for (const accent of accents) {
        expect({ file, accent, defined: ["live", "brand", "futures", "warning", "danger"].includes(accent) }).toEqual({ file, accent, defined: true });
      }
      for (const name of heldBack) expect({ file, name, hit: code.includes(name) }).toEqual({ file, name, hit: false });
      for (const route of routes) {
        for (const q of ['"', "'", "`"]) expect({ file, route, hit: code.includes(`${q}${route}${q}`) }).toEqual({ file, route, hit: false });
      }
    }
  });
});

describe("what a first visit prints", () => {
  it("the front door promotes today's game alongside smaller Rodeo and Showdown doors with emojis (Ruling 819)", () => {
    const html = renderToStaticMarkup(<StartPage />);
    const text = visibleTextFromHtml(html);
    expect(text).toContain("Play today's game");
    expect(text).toContain(
      "Guess what the world thinks will happen. Beat Pure Luck, then beat the people you know.",
    );
    expect(text).not.toContain("Just for fun");
    expect(text).toContain("Nothing to bet, nothing to buy.");
    expect(text).not.toContain("Just a fun quiz.");
    expect(html).toContain('href="/guess?from=start"');
    expect(html).not.toContain('data-testid="start-open-more"');
    expect(text).not.toContain("Other ways to play");
    expect(html).toContain('data-testid="start-more-ways"');
    expect(html).toContain('href="/guess/rodeo"');
    expect(html).toContain('href="/guess/showdown"');
    expect(text).toContain("🤠");
    expect(text).toContain("⚔️");
    expect(html).not.toContain("/guess?mode=together");
    expect(findBannedCopy(text, ALL_COPY_BANS)).toEqual([]);
    // The sentence is read before the button: it comes first in the page.
    expect(html.indexOf("Nothing to bet, nothing to buy.")).toBeLessThan(html.indexOf('data-testid="start-today"'));
    // Daily comes before the smaller secondary doors.
    expect(html.indexOf('data-testid="start-today"')).toBeLessThan(html.indexOf('data-testid="start-way-rodeo"'));
  });

  // The card, the slider at 50% and the line about the numbers are held in
  // `servedDeck14961.test.tsx`, on a mounted page: since #14961 the page deals
  // nothing until it knows whether the served cards or its own are in play.
  it("the Rodeo's first paint says what it is and that it is not betting, and deals nothing yet", () => {
    const html = renderToStaticMarkup(<RodeoPage />);
    const text = visibleTextFromHtml(html);
    expect(text).toContain("Oddly Fun Rodeo");
    expect(text).toContain(NOT_BETTING);
    expect(text).toContain("Opening.");
    expect(html).toContain('data-testid="guess-deck-opening"');
    expect(html).not.toContain('data-testid="rodeo-card"');
    expect(html).not.toContain('data-testid="rodeo-lock"');
    expect(html).not.toContain('data-testid="rodeo-verdict"');
    expect(findBannedCopy(text, ALL_COPY_BANS)).toEqual([]);
  });
});

describe("Showdown, the ten-slider version", () => {
  const seat = (name: string, misses: number[], isLuck = false): Seat => ({ name, misses, isLuck });
  const seeded = (start: number) => {
    let seed = start;
    return () => {
      seed = (seed * 16807) % 2147483647;
      return seed / 2147483647;
    };
  };

  it("keeps a player's miss on one line on the board (at phone width it broke after \"by\")", () => {
    expect(stripComments(read("app/guess/showdown/ShowdownSharedResult.tsx"))).toMatch(/<span className="whitespace-nowrap">off by \{row\.last\}<\/span>/);
  });

  it("is ten cards, and Pure Luck carries the daily game's own name", () => {
    expect(SHOWDOWN_CARDS).toBe(10);
    expect(PURE_LUCK).toBe("Pure Luck");
  });

  it("ranks the lowest average first, and keeps the order people sat down in for a tie", () => {
    expect(averageMiss([])).toBeNull();
    expect(averageMiss([10, 20])).toBe(15);
    const rows = standingsByAverage([seat("Ada", [20, 10]), seat("Grace", [5, 7]), seat(PURE_LUCK, [10, 20], true)]);
    expect(rows.map((r) => r.name)).toEqual(["Grace", "Ada", PURE_LUCK]);
    expect(rows[0]).toMatchObject({ average: 6, last: 7, isLuck: false });
  });

  it("names every seat on the lowest average as a winner, so a tie is said as a tie", () => {
    expect(winners([seat("Ada", [10]), seat("Grace", [4]), seat(PURE_LUCK, [30], true)])).toEqual(["Grace"]);
    expect(winners([seat("Ada", [10]), seat("Grace", [10]), seat(PURE_LUCK, [30], true)])).toEqual(["Ada", "Grace"]);
    expect(winners([seat("Ada", [])])).toEqual([]);
  });

  it("gives the chance to win as the result once the cards are done", () => {
    const done = [seat("Ada", [10, 10]), seat("Grace", [4, 4]), seat(PURE_LUCK, [30, 30], true)];
    expect(winChances(done, 0, [25], seeded(3))).toEqual([0, 100, 0]);
    const tied = [seat("Ada", [10]), seat("Grace", [10]), seat(PURE_LUCK, [30], true)];
    expect(winChances(tied, 0, [25], seeded(3))).toEqual([50, 50, 0]);
  });

  it("moves the chance to win toward whoever is ahead, and it always adds up to 100", () => {
    const pool = luckPool(RODEO_BANK.map((c) => c.answer));
    const even = winChances([seat("Ada", []), seat("Grace", []), seat(PURE_LUCK, [], true)], 10, pool, seeded(11));
    expect(Math.abs(even[0] - even[1])).toBeLessThan(6);
    const ahead = winChances([seat("Ada", [2, 3, 2, 4, 3]), seat("Grace", [30, 28, 35, 31, 29]), seat(PURE_LUCK, [25, 25, 25, 25, 25], true)], 5, pool, seeded(11));
    expect(ahead[0]).toBeGreaterThan(90);
    expect(ahead[1]).toBeLessThan(5);
    for (const set of [even, ahead]) expect(Math.round(set.reduce((s, c) => s + c, 0))).toBe(100);
  });

  it("never shows 0% or 100% while cards remain", () => {
    expect([shownChance(0, true), shownChance(100, true), shownChance(41.6, true)]).toEqual([1, 99, 42]);
    expect([shownChance(0, false), shownChance(100, false)]).toEqual([0, 100]);
  });

  it("gives an empty name a plain one and cuts a long one", () => {
    expect(seatName("  ", 1)).toBe("Player 2");
    expect(seatName(" Ada ", 0)).toBe("Ada");
    expect(seatName("Bartholomew the Third", 0)).toBe("Bartholomew");
  });

  // "Who is playing?" and the rules list are held in `servedDeck14961.test.tsx`,
  // on a mounted page (see the note on the Rodeo's first paint above).
  it("its first paint says it is not betting and has no clock, and the game itself has none", () => {
    const html = renderToStaticMarkup(<ShowdownPage />);
    const text = visibleTextFromHtml(html);
    expect(text).toContain("Oddly Fun Showdown");
    expect(text).toContain(NOT_BETTING);
    expect(text).toContain("No clock");
    expect(text).toContain("Opening.");
    expect(html).not.toContain('data-testid="showdown-start"');
    expect(findBannedCopy(text, ALL_COPY_BANS)).toEqual([]);
    const code = stripComments(read("app/guess/ShowdownGame.tsx"));
    expect(/setInterval|setTimeout|countdown|secondsRemaining/i.test(code)).toBe(false);
  });
});
