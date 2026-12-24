/**
 * #14705: a reader never has to squint at a score, a status or an error.
 *
 * `text-text-muted` is 2.5 to 1 against a white card. It is fine for a dash or an
 * icon that repeats what is said beside it, and it is what the game cards used
 * for "Final", for the losing side's name and for its score. The words now sit
 * in `text-text-secondary` (4.8 to 1), or the stronger grey on a tinted chip,
 * and the winner still reads as the winner by weight.
 *
 * The first half draws the cards and checks every piece of text on them. The
 * second half is the guard for the class: no sentence that tells a reader what
 * went wrong or what to do next is printed in the faintest grey.
 */
import { readdirSync, readFileSync, statSync } from "fs";
import { join, relative } from "path";
import { JSDOM } from "jsdom";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));
jest.mock("next/navigation", () => ({
  __esModule: true,
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), prefetch: jest.fn() }),
  usePathname: () => "/sports",
}));

jest.mock("@/components/Analytics", () => ({
  __esModule: true,
  useAnalyticsContext: () => ({ track: () => {} }),
}));

import EventCard183A, { type UnifiedGameCardData } from "@/components/EventCard183A";
import FeedCard from "@/components/FeedCard";
import type { FeedItem } from "@/lib/types";

/** The colour a text node is painted in: the nearest ancestor that names one. */
function inkOf(node: Node): string | null {
  for (let el = node.parentElement; el; el = el.parentElement) {
    const ink = (el.getAttribute("class") ?? "").split(/\s+/).find((c) => /^text-(?:text|accent|kit)-/.test(c));
    if (ink) return ink;
  }
  return null;
}

/** Words and numbers a sighted reader sees, with their colour. */
function printed(html: string): { text: string; ink: string | null }[] {
  const { window } = new JSDOM(`<body>${html}</body>`);
  const walker = window.document.createTreeWalker(window.document.body, window.NodeFilter.SHOW_TEXT);
  const out: { text: string; ink: string | null }[] = [];
  while (walker.nextNode()) {
    const node = walker.currentNode;
    const text = (node.textContent ?? "").trim();
    if (!/[A-Za-z0-9]/.test(text)) continue; // a dash or a dot says nothing
    if (node.parentElement?.closest(".sr-only, title, [aria-hidden='true']")) continue;
    out.push({ text, ink: inkOf(node) });
  }
  return out;
}

const faint = (html: string) => printed(html).filter((t) => t.ink === "text-text-muted").map((t) => t.text);

const game = (extra: Partial<UnifiedGameCardData> = {}): UnifiedGameCardData => ({
  id: 1,
  sport: "basketball_nba",
  sport_name: "NBA",
  home_team: "Riverton Hawks",
  away_team: "Lakeside Bears",
  commence_time: "2020-03-01T20:00:00Z",
  status: "completed",
  home_score: 101,
  away_score: 96,
  home_color: "#1D4ED8",
  away_color: "#B91C1C",
  home_prob: 1,
  away_prob: 0,
  pregame_home_pct: 44,
  pregame_away_pct: 56,
  projected_home: null,
  projected_away: null,
  live_clock_label: null,
  ...extra,
});

describe("#14705: the game card", () => {
  const draw = (extra?: Partial<UnifiedGameCardData>) =>
    renderToStaticMarkup(<EventCard183A card={game(extra)} surface="standard" />);

  test("finished: the status, both names, both scores and the pregame chances are readable", () => {
    const html = draw();
    expect(printed(html).map((t) => t.text).join(" ")).toMatch(/Final.*Bears.*56%.*96.*Hawks.*44%.*101/);
    expect(faint(html)).toEqual([]);
  });

  test("the winner is still the winner: darker ink and heavier type", () => {
    const words = printed(draw());
    expect(words.find((t) => /Hawks/.test(t.text))!.ink).toBe("text-text-primary");
    expect(words.find((t) => /Bears/.test(t.text))!.ink).toBe("text-text-secondary");
  });

  test.each([
    ["before the game", { status: "upcoming", home_score: null, away_score: null, home_prob: 0.6, away_prob: 0.4 }],
    ["stopped with no result", { status: "suspended", home_prob: 0.6, away_prob: 0.4 }],
    [
      "a drawn soccer game",
      { sport: "soccer_epl", home_score: 1, away_score: 1, pregame_draw_pct: 27, draw_prob: 0.2, home_prob: 0.4, away_prob: 0.4 },
    ],
    [
      "a finished tennis match, lost sets included",
      {
        sport: "tennis_atp",
        home_score: 2,
        away_score: 1,
        tennis_sets: [
          { home: 6, away: 4 },
          { home: 6, away: 7, tiebreak_home: 3 },
          { home: 6, away: 2 },
        ],
      },
    ],
  ])("%s", (_state, extra) => {
    expect(faint(draw(extra as Partial<UnifiedGameCardData>))).toEqual([]);
  });
});

describe("#14705: the older feed card, still drawn when the new one is switched off", () => {
  const flag = process.env.NEXT_PUBLIC_GAME_CARD_183A;
  beforeAll(() => {
    process.env.NEXT_PUBLIC_GAME_CARD_183A = "false";
  });
  afterAll(() => {
    if (flag === undefined) delete process.env.NEXT_PUBLIC_GAME_CARD_183A;
    else process.env.NEXT_PUBLIC_GAME_CARD_183A = flag;
  });

  test("finished: FINAL, the losing side and its score are readable", () => {
    const item = {
      type: "event",
      score: 50,
      reason: "",
      headline: null,
      data: {
        id: 1,
        sport: "basketball_nba",
        home_team: "Riverton Hawks",
        away_team: "Lakeside Bears",
        commence_time: "2020-03-01T20:00:00Z",
        completed_at: "2020-03-01T22:30:00Z",
        status: "completed",
        home_score: 101,
        away_score: 96,
      },
    } as unknown as FeedItem;
    const html = renderToStaticMarkup(<FeedCard item={item} />);
    const words = printed(html);
    expect(words.map((t) => t.text)).toEqual(expect.arrayContaining(["FINAL", "96", "101"]));
    // The chip is tinted, so it takes the stronger grey.
    expect(words.find((t) => t.text === "FINAL")!.ink).toBe("text-text-secondary-strong");
    expect(faint(html)).toEqual([]);
  });
});

describe("#14705: what went wrong, and what to do next", () => {
  const ROOT = process.cwd();
  /** The owner's own tools and the design previews, which no reader opens. */
  const NOT_READER = /(?:^|\/)(?:admin|grade|kernels-preview|[\w-]*preview)(?:\/|$)/;
  const files = (dir: string): string[] =>
    readdirSync(join(ROOT, dir)).flatMap((name) => {
      const path = join(dir, name);
      if (NOT_READER.test(path)) return [];
      if (statSync(join(ROOT, path)).isDirectory()) return files(path);
      return name.endsWith(".tsx") ? [path] : [];
    });
  const SENTENCE =
    /className="([^"]*)"[^>]*>\s*((?:Couldn|Could not|We couldn|Can(?:&apos;|')t|Unable|Failed|Try |Something went|No (?:results|markets|games|matches) found)[^<{]*)/g;
  const muted = (classes: string) => classes.split(/\s+/).includes("text-text-muted");

  test("the scan can see the fault", () => {
    const sample = '<p className="text-xs text-text-muted">Failed to load rain data</p>';
    const hits = [...sample.matchAll(SENTENCE)].filter((m) => muted(m[1]));
    expect(hits).toHaveLength(1);
    // A button that is only faint while it is switched off is not a sentence.
    expect(muted("text-accent-brand disabled:text-text-muted")).toBe(false);
  });

  test("no error or instruction on the website is printed in the faintest grey", () => {
    const paths = [...files("app"), ...files("components")];
    expect(paths.length).toBeGreaterThan(200);
    const found = paths.flatMap((path) => {
      const source = readFileSync(join(ROOT, path), "utf8");
      return [...source.matchAll(SENTENCE)]
        .filter((m) => muted(m[1]))
        .map((m) => `${relative(".", path)}: ${m[2].trim()}`);
    });
    expect(found).toEqual([]);
  });
});
