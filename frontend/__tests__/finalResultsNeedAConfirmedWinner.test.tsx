/**
 * "Final Results" is printed only over a market somebody is confirmed to have won.
 *
 * What a reader saw: a season-long market, opened in the middle of its season, said
 * "This market has been settled." above a table headed "Final Results", with no winner
 * anywhere on the page. Our data had closed the market and nobody had graded it.
 *
 * `contracts/futures_result_state.json` lists every kind of closed market, and the
 * server's test reads the same file. Each one is drawn here as the real page, the real
 * link preview and the real share picture, and twice: as the server answers now, and as
 * an older server answers, because the website is deployed before the server.
 */
import { JSDOM } from "jsdom";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

let mockQuery = "";
jest.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(mockQuery),
  useRouter: () => ({ replace: () => {}, push: () => {} }),
}));

let mockMarket: unknown = null;
let mockHistory: unknown = undefined;
jest.mock("swr", () => ({
  __esModule: true,
  default: (key: unknown) => {
    const tag = Array.isArray(key) ? key[0] : key;
    const data =
      tag === "futures-market" ? mockMarket : tag === "futures-history" ? mockHistory : undefined;
    return { data, error: null, isLoading: false, mutate: () => {} };
  },
}));
jest.mock("@/hooks", () => ({
  usePageTracking: () => {},
  useScrollDepth: () => {},
  useEngagementTime: () => {},
  usePinnedFutures: () => ({ isPinned: () => false, togglePin: () => {}, isMaxReached: false }),
}));
jest.mock("@/components/Analytics", () => ({
  useAnalyticsContext: () => ({ track: () => {} }),
}));

/** What the share picture route handed to the drawing library. */
const mockDrawn: { element: React.ReactElement; options: unknown }[] = [];
jest.mock("next/og", () => ({
  __esModule: true,
  ImageResponse: function ImageResponse(element: React.ReactElement, options: unknown) {
    mockDrawn.push({ element, options });
    return { __stub: "ImageResponse" };
  },
}));

import FuturesDetailPage from "../app/futures/[id]/page";
import { generateMetadata } from "@/app/futures/[id]/layout";
import FuturesOgImage from "@/app/futures/[id]/opengraph-image";
import { outcomeRowVerdict } from "@/components/futures/OutcomeRow";
import { createFuturesDetailReconciler } from "@/lib/futuresDetailStream";
import { futuresResultState, settledRowVerdict } from "@/lib/futuresResultState";
import { UNFURL_CACHE_MOVING, UNFURL_CACHE_SETTLED } from "@/lib/unfurlImageCache";
import type { FuturesMarket, FuturesMarketDetailResponse, SettlementDisplay } from "@/lib/types";
import CONTRACT from "../../contracts/futures_result_state.json";

/* ───────────────────────────── the made-up market ───────────────────────────── */

type Row = {
  name: string;
  probability: number | null;
  is_winner?: boolean | null;
  resolution_source?: string | null;
  settlement_display?: SettlementDisplay;
};
type Case = {
  name: string;
  market: Record<string, unknown>;
  outcomes: Row[];
  result_state: string | null;
};
type Served = Record<string, unknown> & { outcomes: (Row & { id: number })[] };

const CASES = CONTRACT.cases as unknown as Case[];
const TITLE = "Harbor Cup Champion";
const ID = "88001";

const caseNamed = (name: string): Case => {
  const found = CASES.find((c) => c.name === name);
  if (!found) throw new Error(`no case named ${name}`);
  return found;
};

/** One case as `/api/futures/{id}` answers it. An older server sends no `result_state`. */
function answer(c: Case, sendsState = true): Served {
  return {
    id: Number(ID),
    name: TITLE,
    description: null,
    sport: "soccer_other",
    sport_name: "Other Soccer",
    category: "championship",
    llm_sport_category: "soccer",
    external_id: "made-up-88001",
    commence_time: "2020-02-10T18:00:00+00:00",
    resolution_date: "2020-02-15T18:00:00+00:00",
    bookmakers: [],
    category_tags: [],
    created_at: "2020-02-10T18:00:00+00:00",
    updated_at: "2020-02-15T18:00:00+00:00",
    ...c.market,
    outcome_count: c.outcomes.length,
    outcomes: c.outcomes.map((row, i) => ({
      id: i + 1,
      american_odds: null,
      rank: i + 1,
      rank_change_24h: null,
      probability_change_24h: null,
      opening_probability: 0.3,
      opening_american_odds: null,
      last_updated: "2020-02-14T18:00:00+00:00",
      ...row,
    })),
    ...(sendsState ? { result_state: c.result_state } : {}),
  };
}

/** Enough recorded probabilities to draw the chart, or too few of them. */
function recorded(market: Served, { sparse = false, readings = 3 } = {}) {
  const times = ["2020-02-11T12:00:00Z", "2020-02-12T12:00:00Z", "2020-02-13T12:00:00Z"];
  return {
    market_id: market.id,
    market_name: market.name,
    hours: 720,
    sparse,
    outcomes: market.outcomes.map((o) => ({
      outcome_id: o.id,
      name: o.name,
      history: times.slice(0, readings).map((timestamp, i) => ({
        timestamp,
        probability: 0.3 + i / 50,
        american_odds: null,
        bookmaker: "made-up",
      })),
    })),
  };
}

function draw(market: Served, opts: { query?: string; history?: unknown } = {}): string {
  mockQuery = opts.query ?? "";
  mockMarket = market;
  mockHistory = opts.history ?? recorded(market);
  try {
    return renderToStaticMarkup(<FuturesDetailPage params={{ id: ID }} />);
  } finally {
    mockQuery = "";
  }
}

/* ─────────────────────────────── reading the page ─────────────────────────────── */

const { DOMParser, NodeFilter } = new JSDOM("").window;

/** The page as a browser reads it. */
const parse = (html: string): Document => new DOMParser().parseFromString(html, "text/html");

/** The words on the page in reading order, without tags, attributes or styling. */
function read(html: string): string {
  const page = parse(html);
  const texts = page.createTreeWalker(page.body, NodeFilter.SHOW_TEXT);
  const found: string[] = [];
  while (texts.nextNode()) found.push(texts.currentNode.textContent ?? "");
  return found.join(" ").replace(/\s+/g, " ").trim();
}

/** The words in the first element with this test id, or null when it is not drawn. */
function words(html: string, id: string): string | null {
  return parse(html).querySelector(`[data-testid="${id}"]`)?.textContent?.trim() ?? null;
}

/** The title over the options: every section title that names them, in order. */
function optionTitles(html: string): string[] {
  return [...read(html).matchAll(/Final Results|All Outcomes/g)].map((m) => m[0]);
}

const SETTLED = "This market has been settled.";
const NONE_WON = "This market has been settled. None of the listed options won.";
const CLOSED = "This market is closed. No winner has been confirmed.";
const VOIDED = "This market was voided.";
const WITHDRAWN = "This market is no longer offered.";
const BANNERS = [NONE_WON, SETTLED, CLOSED, VOIDED, WITHDRAWN];

/** The sentence across the top of the page, or null when there is none. */
function banner(html: string): string | null {
  const text = read(html);
  return BANNERS.find((b) => text.includes(b)) ?? null;
}

/* ─────────────────────────── what each page has to say ─────────────────────────── */

type Says = {
  /** Over the options. */
  title: "Final Results" | "All Outcomes";
  banner: string | null;
  /** The word beside the market's name, and the smaller words next to it. */
  chip: string | null;
  beside: string | null;
  /** The name printed as the winner at the top of the page. */
  winner: string | null;
  /** Under the chart. */
  caption: string | null;
};

const OPEN: Says = {
  title: "All Outcomes",
  banner: null,
  chip: null,
  beside: null,
  winner: null,
  caption: null,
};
const WON: Says = {
  title: "Final Results",
  banner: SETTLED,
  chip: "Won",
  beside: null,
  winner: "Harbor Gulls",
  caption: "Settled — Harbor Gulls won.",
};
const UNCONFIRMED: Says = {
  title: "All Outcomes",
  banner: CLOSED,
  chip: "Closed",
  beside: null,
  winner: null,
  caption: "No winner confirmed; chart shows recorded probabilities.",
};
const ALL_UNKNOWN: Says = {
  ...UNCONFIRMED,
  beside: "Result unknown",
  caption: "Result unknown; chart shows recorded probabilities.",
};
const VOID: Says = {
  title: "All Outcomes",
  banner: VOIDED,
  chip: "Resolved",
  beside: "Voided · neither side won",
  winner: null,
  caption: "Voided · neither side won; chart shows recorded probabilities.",
};

const SAYS: Record<string, Says> = {
  "open and trading": OPEN,
  "open past its own end date": OPEN,
  "open with one option already called": OPEN,
  "withdrawn by the venue": { ...OPEN, banner: WITHDRAWN },
  "one winner": WON,
  "one winner, one result unknown": {
    ...WON,
    caption: "Settled — Harbor Gulls won. Some results unknown.",
  },
  "one option, and it won": WON,
  "several winners where several can win": {
    ...WON,
    chip: "Resolved",
    winner: null,
    caption: "Settled.",
  },
  "served before grades carried a source": WON,
  "one option, and it lost": {
    ...UNCONFIRMED,
    banner: SETTLED,
    chip: "Resolved",
    caption: "Settled.",
  },
  "every option lost": {
    ...UNCONFIRMED,
    banner: NONE_WON,
    chip: "Resolved",
    caption: "Settled.",
  },
  "voided by the venue": VOID,
  "voided, with each grade taken back": VOID,
  "one option voided, the rest lost": UNCONFIRMED,
  "one winner, one option voided": {
    ...WON,
    caption: "Settled — Harbor Gulls won. Some results unknown.",
  },
  "closed with nothing graded": ALL_UNKNOWN,
  "closed with nothing graded, no verdicts served": UNCONFIRMED,
  "one option, and nothing graded": UNCONFIRMED,
  "some lost, the rest unknown": UNCONFIRMED,
  "two winners where only one can win": UNCONFIRMED,
  "both sides lost": UNCONFIRMED,
  "a winner flag over a price that decided nothing": ALL_UNKNOWN,
  "a winner flag nobody signed": UNCONFIRMED,
  "every grade taken back": UNCONFIRMED,
  "a source named, and no result entered": UNCONFIRMED,
  // Nothing was ever listed, so there is no chart to put a caption under.
  "closed with no options": { ...UNCONFIRMED, caption: null },
};

const SERVERS: [string, boolean][] = [
  ["the server's own answer", true],
  ["an older server", false],
];

test("every case in the shared table has its page written down here, and no other", () => {
  expect(CASES.map((c) => c.name).sort()).toEqual(Object.keys(SAYS).sort());
});

describe.each(SERVERS)("the page, from %s", (_server, sendsState) => {
  test.each(CASES.map((c) => [c.name, c] as const))("%s", (name, c) => {
    const html = draw(answer(c, sendsState));
    expect({
      title: optionTitles(html),
      banner: banner(html),
      chip: words(html, "hero-resolved-chip"),
      beside: words(html, "hero-result-unknown"),
      winner: words(html, "hero-resolved-name"),
      caption: words(html, "futures-settled-caption"),
    }).toEqual({ ...SAYS[name], title: [SAYS[name].title] });
  });
});

describe("a closed market nobody has graded", () => {
  const ungraded = [
    "closed with nothing graded",
    "closed with nothing graded, no verdicts served",
    "one option, and nothing graded",
    "a winner flag over a price that decided nothing",
    "a winner flag nobody signed",
    "every grade taken back",
    "a source named, and no result entered",
    "closed with no options",
  ];

  test.each(ungraded)("claims no result anywhere on the page: %s", (name) => {
    const market = answer(caseNamed(name));
    for (const query of ["", "atlas=1"]) {
      for (const history of [
        recorded(market),
        recorded(market, { sparse: true }),
        recorded(market, { readings: 1 }),
        recorded(market, { sparse: true, readings: 1 }),
      ]) {
        const text = read(draw(market, { query, history }));
        // The page is there, so the absences below mean something.
        expect(text).toContain(CLOSED);
        expect(text).not.toMatch(/\b(final|settled|resolved|won|lost|result →|→ result)\b/i);
      }
    }
  });

  test("still lists every option at the last recorded probability", () => {
    const text = read(draw(answer(caseNamed("closed with nothing graded"))));
    for (const wanted of ["Harbor Gulls", "Pine Owls", "Copper Foxes", "41%", "33%", "26%"]) {
      expect(text).toContain(wanted);
    }
    expect(text.split("Last recorded")).toHaveLength(4);
  });
});

describe("the line about the probabilities no longer moving", () => {
  const noLongerUpdate = (name: string, history: { sparse?: boolean; readings?: number }) => {
    const market = answer(caseNamed(name));
    const text = read(draw(market, { history: recorded(market, history) }));
    return [...text.matchAll(/(\w+) — probabilities no longer update/g)].map((m) => m[1]);
  };
  // A sparse answer prints it beside the chart's buttons; a chart with too little to
  // draw prints it in the empty chart. Both read the same rule.
  const sparse = { sparse: true };
  const tooLittle = { readings: 0 };

  test.each([
    ["one winner", "Final"],
    ["several winners where several can win", "Final"],
    ["every option lost", "Final"],
    ["voided by the venue", "Final"],
    ["closed with nothing graded", "Closed"],
    ["some lost, the rest unknown", "Closed"],
    ["two winners where only one can win", "Closed"],
  ])("%s says %s", (name, word) => {
    expect(noLongerUpdate(name, sparse)).toEqual([word]);
    expect(noLongerUpdate(name, tooLittle)).toEqual([word]);
  });

  test.each(["open and trading", "open past its own end date", "withdrawn by the venue"])(
    "%s says nothing",
    (name) => {
      expect(noLongerUpdate(name, sparse)).toEqual([]);
      expect(noLongerUpdate(name, tooLittle)).toEqual([]);
    },
  );
});

describe("the page's second layout", () => {
  const second = (name: string, sendsState = true) =>
    draw(answer(caseNamed(name), sendsState), { query: "atlas=1" });

  test.each([
    ["one winner", "Settled", "✓ Won"],
    ["several winners where several can win", "Settled", "Resolved"],
    ["one option, and it lost", "Settled", "✗ Lost"],
    ["every option lost", "Settled", "Resolved"],
    ["voided by the venue", "Settled", "Resolved"],
    ["closed with nothing graded", "Closed", "Closed"],
    ["one option, and nothing graded", "Closed", "Closed"],
    ["both sides lost", "Closed", "Closed"],
    ["a winner flag nobody signed", "Closed", "Closed"],
  ])("%s: %s, then %s", (name, state, chip) => {
    for (const sendsState of [true, false]) {
      const html = second(name, sendsState);
      expect(read(html)).toContain(`Other Soccer · ${state}`);
      expect(words(html, "hero-resolved-chip")).toBe(chip);
      expect(banner(html)).toBe(SAYS[name].banner);
    }
  });

  test.each([
    ["one winner", "Opening → result"],
    ["one option, and it won", "Opening → result"],
    ["every option lost", "Opening → result"],
    ["closed with nothing graded", "Opening → recorded"],
    ["one option, and nothing graded", "Opening → recorded"],
    ["a winner flag over a price that decided nothing", "Opening → recorded"],
    ["open and trading", "Opening → recorded"],
  ])("%s: the options are headed %s", (name, heading) => {
    const text = read(second(name));
    expect([...text.matchAll(/Opening → \w+/g)].map((m) => m[0])).toEqual([heading]);
  });
});

describe("a market drawn as a ladder of dates", () => {
  const called = { is_winner: true, resolution_source: "api_settlement", probability: 1 };
  const missed = { is_winner: false, resolution_source: "api_settlement", probability: 0 };
  const ladder = (state?: string): Served => ({
    ...answer({
      name: "a ladder",
      market: {
        status: "resolved",
        source: "kalshi",
        mutually_exclusive: false,
        market_type: "quantity",
      },
      outcomes: [
        { name: "Before April 2020", ...missed },
        { name: "Before July 2020", ...called },
        { name: "Before October 2020", ...called },
      ],
      result_state: "winner_confirmed",
    }),
    ...(state ? { result_state: state } : {}),
  });

  test("is headed Final Results when its dates have been called", () => {
    const html = draw(ladder());
    expect(html).toContain('aria-label="Before July 2020:');
    expect(html).not.toContain('data-testid="outcome-row"');
    expect(optionTitles(html)).toEqual(["Final Results"]);
  });

  test("is not when the server says no winner is confirmed", () => {
    const html = draw(ladder("unconfirmed"));
    expect(html).toContain('aria-label="Before July 2020:');
    expect(optionTitles(html)).toEqual(["All Outcomes"]);
  });
});

describe("the server's answer decides", () => {
  test("an unconfirmed market names nobody, whatever its rows say", () => {
    const market = { ...answer(caseNamed("one winner")), result_state: "unconfirmed" };
    const html = draw(market);
    expect(optionTitles(html)).toEqual(["All Outcomes"]);
    expect(banner(html)).toBe(CLOSED);
    expect(words(html, "hero-resolved-chip")).toBe("Closed");
    expect(words(html, "hero-resolved-name")).toBeNull();
    expect(words(html, "futures-settled-caption")).toBe(UNCONFIRMED.caption);
  });

  test("a word this page does not know is worked out from the rows", () => {
    const market = { ...answer(caseNamed("one winner")), result_state: "a_later_idea" };
    expect(optionTitles(draw(market))).toEqual(["Final Results"]);
  });

  test("unless a live update kept an older row, so the rows on screen decide", () => {
    const several = { ...caseNamed("closed with nothing graded, no verdicts served") };
    several.market = { ...several.market, mutually_exclusive: false };
    const held = answer(several);
    const graded = answer(several);
    graded.result_state = "winner_confirmed";
    graded.outcomes[0] = {
      ...graded.outcomes[0],
      probability: 1,
      is_winner: true,
      resolution_source: "api_settlement",
    };
    // The same reading time with another number, so the page keeps the row it has.
    const shown = createFuturesDetailReconciler(held as unknown as FuturesMarketDetailResponse)
      .adopt(graded as unknown as FuturesMarketDetailResponse);
    expect(shown.outcomes.some((row) => row.is_winner)).toBe(false);
    const html = draw(shown as unknown as Served);
    expect(optionTitles(html)).toEqual(["All Outcomes"]);
    expect(banner(html)).toBe(CLOSED);
  });

  test("and it says nothing about a market that is still open", () => {
    const market = { ...answer(caseNamed("open and trading")), result_state: "winner_confirmed" };
    expect(futuresResultState(market as unknown as FuturesMarket)).toBeNull();
    expect(optionTitles(draw(market))).toEqual(["All Outcomes"]);
  });
});

describe("where the number comes from", () => {
  const button = (name: string) => {
    const html = draw({ ...answer(caseNamed(name)), settlement_note: "A made-up note." });
    return /Where this \w+ comes from/.exec(read(html))?.[0] ?? null;
  };

  test.each([
    ["one winner", "Where this result comes from"],
    ["every option lost", "Where this result comes from"],
    ["closed with nothing graded", "Where this number comes from"],
    ["open and trading", "Where this number comes from"],
  ])("%s: %s", (name, label) => {
    expect(button(name)).toBe(label);
  });
});

/* ───────────────────────────── a link to the page ───────────────────────────── */

describe("a link to the market", () => {
  const sends = (market: unknown) => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => market,
    }) as unknown as typeof fetch;
  };
  const preview = async (market: unknown) => {
    sends(market);
    const m = await generateMetadata({ params: Promise.resolve({ id: ID }) });
    const slots = [m.title, m.openGraph?.title, m.twitter?.title].map(String);
    return { title: slots[0], slots, description: String(m.description) };
  };
  const picture = async (market: unknown) => {
    sends(market);
    mockDrawn.length = 0;
    await FuturesOgImage({ params: { id: ID } });
    expect(mockDrawn).toHaveLength(1);
    const { headers } = mockDrawn[0].options as { headers: Record<string, string> };
    return {
      text: read(renderToStaticMarkup(mockDrawn[0].element)),
      kept: headers["cache-control"],
    };
  };
  const BOARD = "See the full probability board on Bain Luck.";

  test.each(CASES.filter((c) => c.result_state !== null).map((c) => [c.name, c] as const))(
    "says what the page says: %s",
    async (name, c) => {
      for (const sendsState of [true, false]) {
        const market = answer(c, sendsState);
        const { title, slots, description } = await preview(market);
        const { text, kept } = await picture(market);
        const { winner, chip } = SAYS[name];
        if (winner) {
          expect(title).toBe(`${winner} won - ${TITLE}`);
          expect(description).toBe(`${winner} won (${TITLE}). ${BOARD}`);
          expect(text).toContain(`${winner} WON`);
        } else {
          for (const slot of slots) expect(slot).not.toMatch(/\bwon\b/i);
          expect(title).toBe(TITLE);
          expect(text).not.toContain("WON");
        }
        if (chip === "Closed") {
          expect(description).toBe(`${TITLE}. ${CLOSED} ${BOARD}`);
          expect(text).toContain(`${TITLE} CLOSED`);
          expect(text).not.toContain("RESOLVED");
        } else if (!winner) {
          expect(description).toBe(`${TITLE}. This market has resolved. ${BOARD}`);
          expect(text).toContain(`${TITLE} RESOLVED`);
        }
        // A closed market can still be graded, so its picture is not kept for a day.
        expect(kept).toBe(chip === "Closed" ? UNFURL_CACHE_MOVING : UNFURL_CACHE_SETTLED);
      }
    },
  );
});

/* ───────────────────────── one rule for rows and market ───────────────────────── */

describe("the rule", () => {
  test.each(CASES.map((c) => [c.name, c] as const))("gives the shared answer: %s", (_name, c) => {
    const older = answer(c, false) as unknown as FuturesMarket;
    expect(futuresResultState(older)).toBe(c.result_state);
    const reversed = { ...older, outcomes: [...(older.outcomes ?? [])].reverse() };
    expect(futuresResultState(reversed)).toBe(c.result_state);
  });

  test("reads an even older answer, without a verdict on each row, the same way", () => {
    const targeted = CASES.filter((c) => c.market.source === "polymarket");
    expect(targeted.length).toBeGreaterThan(5);
    for (const c of targeted) {
      const bare = answer(c, false);
      for (const row of bare.outcomes) delete row.settlement_display;
      expect([c.name, futuresResultState(bare as unknown as FuturesMarket)]).toEqual([
        c.name,
        c.result_state,
      ]);
    }
  });

  test("has no answer without a market", () => {
    expect(futuresResultState(undefined)).toBeNull();
    expect(futuresResultState(null)).toBeNull();
  });

  test("calls a row exactly what the row calls itself", () => {
    const missing = Symbol("not sent");
    const sources = [missing, null, "", "api_settlement", "clob_authoritative", "ungradeable_result"];
    const flags = [missing, null, true, false];
    const verdicts = [missing, null, "won", "lost", "unknown", "void"];
    const seen = new Set<string | null>();
    for (const source of sources)
      for (const flag of flags)
        for (const verdict of verdicts) {
          const row: Record<string, unknown> = {};
          if (source !== missing) row.resolution_source = source;
          if (flag !== missing) row.is_winner = flag;
          if (verdict !== missing) {
            row.settlement_display =
              verdict === null ? null : { verdict: verdict as string, basis: "made_up" };
          }
          const typed = row as Parameters<typeof settledRowVerdict>[0];
          const ours = settledRowVerdict(typed);
          const printed = outcomeRowVerdict(typed as Parameters<typeof outcomeRowVerdict>[0], true);
          expect([row, ours === "void" ? null : ours]).toEqual([row, printed]);
          seen.add(ours);
        }
    expect([...seen].map(String).sort()).toEqual(["lost", "null", "void", "won"]);
  });
});
