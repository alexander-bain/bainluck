// "Moving now" (#9878), as drawn. Each card is one market whose chance moved
// sharply and held; related markets that moved with it are folded underneath.
//
// What these tests hold the drawing to:
//   - the numbers on the card are the numbers the server sent, and nothing else;
//   - a read that failed is drawn as a failure, never as "nothing moved";
//   - the strip stays inside the light design tokens and the product's words.

import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

let swrState: Record<string, unknown> = {};
const swrCalls: unknown[][] = [];

jest.mock("swr", () => ({
  __esModule: true,
  default: (...args: unknown[]) => {
    swrCalls.push(args);
    return { mutate: () => undefined, ...swrState };
  },
}));
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({
    href,
    children,
    ...rest
  }: {
    href: string;
    children: React.ReactNode;
  } & Record<string, unknown>) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

import BreakingRipplesStrip, {
  BreakingRipplesView,
  RippleStorylineCard,
} from "@/components/moves/BreakingRipplesStrip";
import type {
  BreakingRipplesResponse,
  RippleMove,
  RippleStoryline,
} from "@/lib/moves/ripples";

function move(changes: Partial<RippleMove> = {}): RippleMove {
  return {
    market_id: 101,
    outcome_id: 1001,
    title: "League champion",
    outcome: "Harbor City",
    before_percent: 30,
    now_percent: 52,
    points: 22,
    window_hours: 6,
    tag: "Surging",
    ...changes,
  };
}

const TEAM_STORY: RippleStoryline = {
  key: "team-1",
  tag: "Surging",
  link: "team",
  label: "Harbor City",
  lead: move(),
  ripples: [
    move({ market_id: 102, outcome_id: 1002, title: "Division winner", before_percent: 45, now_percent: 60, points: 15 }),
    move({ market_id: 103, outcome_id: 1003, title: "Best record", before_percent: 40, now_percent: 49, points: 9 }),
  ],
};

const FALLING_STORY: RippleStoryline = {
  key: "bill-1",
  tag: "Plunging",
  link: null,
  label: null,
  lead: move({
    market_id: 201,
    outcome_id: 2001,
    title: "Will the transit plan pass this year?",
    outcome: "Yes",
    before_percent: 61,
    now_percent: 38,
    points: -23,
    window_hours: 1,
    tag: "Plunging",
  }),
  ripples: [],
};

const TURNING_STORY: RippleStoryline = {
  key: "turn-1",
  tag: "Reversing",
  link: null,
  label: null,
  lead: move({
    market_id: 301,
    outcome_id: 3001,
    title: "Best Picture winner",
    outcome: "The Long Tide",
    before_percent: 44,
    now_percent: 52,
    points: 8,
    window_hours: 24,
    tag: "Reversing",
  }),
  ripples: [],
};

// 40 a day ago, 58 this morning, 41 now: the shape the server sends for a turn.
const GIVEN_BACK_STORY: RippleStoryline = {
  key: "bridge-1",
  tag: "Reversing",
  link: null,
  label: null,
  lead: move({
    market_id: 401,
    outcome_id: 4001,
    title: "Will the Tidewater bridge reopen before June?",
    outcome: "Yes",
    before_percent: 58,
    now_percent: 41,
    points: -17,
    window_hours: 6,
    tag: "Reversing",
    earlier_percent: 40,
    earlier_hours: 24,
  }),
  ripples: [],
};

// A yes-or-no lead prints no name, so the fold line has to carry it.
const NAMED_IN_THE_FOLD_STORY: RippleStoryline = {
  key: "team-2",
  tag: "Surging",
  link: "team",
  label: "Harbor City",
  lead: move({
    market_id: 501,
    outcome_id: 5001,
    title: "Will Harbor City reach the final?",
    outcome: "Yes",
  }),
  ripples: [
    move({
      market_id: 502,
      outcome_id: 5002,
      title: "Will Harbor City finish the regular season with the best record in the Coastal League?",
      outcome: "Yes",
      before_percent: 45,
      now_percent: 60,
      points: 15,
    }),
  ],
};

function answer(storylines: RippleStoryline[]): BreakingRipplesResponse {
  return {
    storylines,
    generated_at: "2026-07-01T18:00:00+00:00",
    considered: { markets: 60, outcomes: 80, moves: storylines.length },
  };
}

const text = (html: string) =>
  html
    .replace(/<[^>]+>/g, " ")
    .replace(/&#x27;/g, "'")
    .replace(/\s+/g, " ")
    .trim();

describe("one storyline", () => {
  const html = renderToStaticMarkup(<RippleStorylineCard storyline={TEAM_STORY} />);
  const words = text(html);

  it("leads with the market, who it is about, and the two numbers", () => {
    expect(words).toContain("League champion");
    expect(words).toContain("Harbor City");
    expect(words).toContain("52%");
    expect(words).toContain("from 30%");
    expect(words).toContain("▲ 22");
    expect(words).toContain("Surging");
    expect(words).toContain("Last 6 hours");
  });

  it("prints the present number once, larger than anything else on the card", () => {
    expect(html.match(/>52%</g)).toHaveLength(1);
    expect(html).toMatch(/text-3xl[^"]*"[^>]*>52%</);
  });

  it("opens the market it describes", () => {
    expect(html).toContain('href="/futures/101"');
    expect(html).toContain('href="/futures/102"');
    expect(html).toContain('href="/futures/103"');
  });

  it("folds the related markets under one line that counts them", () => {
    expect(html).toContain("<details");
    expect(html).not.toMatch(/<details[^>]*\sopen/);
    // The card already prints "Harbor City" under the title, so the fold
    // line does not say it again.
    expect(words).toContain("2 related markets also moved");
    expect(words).not.toContain("Harbor City: 2 related");
    expect(words).toContain("Division winner");
    expect(words).toContain("45% → 60%");
    expect(words).toContain("▲ 15");
    expect(words).toContain("Best record");
    expect(words).toContain("40% → 49%");
    expect(words).toContain("▲ 9");
  });

  it("says the whole move in words for a screen reader", () => {
    expect(html).toContain(
      'aria-label="League champion, Harbor City: 30% to 52%. Up 22 points in the last 6 hours."',
    );
    expect(html).toContain(
      'aria-label="Division winner, Harbor City: 45% to 60%. Up 15 points in the last 6 hours."',
    );
  });

  it("names what joins the markets when the card itself does not", () => {
    const named = text(renderToStaticMarkup(<RippleStorylineCard storyline={NAMED_IN_THE_FOLD_STORY} />));
    expect(named).toContain("Harbor City: 1 related market also moved");
  });

  it("gives a related market's title the full width, with its numbers underneath", () => {
    // Beside the numbers, a title has about half the card and loses its last
    // words on a phone. The title comes first, on its own lines.
    const row = html.match(/<a href="\/futures\/102"[^>]*>(.*?)<\/a>/)?.[1] ?? "";
    expect(html).toMatch(/<a href="\/futures\/102"[^>]*class="[^"]*\bflex-col\b/);
    expect(row).toMatch(/^<span class="[^"]*\bline-clamp-2\b[^"]*">Division winner<\/span>/);
    const afterTitle = row.slice(row.indexOf("</span>") + "</span>".length);
    expect(afterTitle).toContain("Harbor City");
    expect(afterTitle).toContain("45% → 60%");
    expect(row.indexOf("Division winner")).toBeLessThan(row.indexOf("45% → 60%"));
    // The title is not inside the row that holds the numbers.
    expect(afterTitle).not.toContain("Division winner");
  });

  it("gives the lead's title three lines before it is cut", () => {
    expect(html).toMatch(/<span class="[^"]*\bline-clamp-3\b[^"]*">League champion<\/span>/);
  });

  it("has no fold when nothing moved alongside", () => {
    const alone = renderToStaticMarkup(<RippleStorylineCard storyline={FALLING_STORY} />);
    expect(alone).not.toContain("<details");
    expect(text(alone)).not.toMatch(/also moved/);
  });
});

describe("direction", () => {
  it("a fall is drawn down, in the falling colour", () => {
    const html = renderToStaticMarkup(<RippleStorylineCard storyline={FALLING_STORY} />);
    const words = text(html);
    expect(words).toContain("38%");
    expect(words).toContain("from 61%");
    expect(words).toContain("▼ 23");
    expect(words).not.toContain("▲");
    expect(words).toContain("Plunging");
    expect(words).toContain("Last hour");
    expect(html).toContain("text-accent-danger");
    expect(html).not.toContain("text-accent-brand");
    expect(html).toContain("Down 23 points in the last hour.");
  });

  it("a rise is drawn up, in the rising colour", () => {
    const html = renderToStaticMarkup(<RippleStorylineCard storyline={TEAM_STORY} />);
    expect(html).toContain("text-accent-brand");
    expect(html).not.toContain("text-accent-danger");
    expect(text(html)).not.toContain("▼");
  });

  it("a turn keeps its word plain and its arrow in the direction it ended", () => {
    const html = renderToStaticMarkup(<RippleStorylineCard storyline={TURNING_STORY} />);
    expect(html).toMatch(/text-text-primary[^"]*"[^>]*>Reversing</);
    expect(text(html)).toContain("▲ 8");
    expect(text(html)).toContain("Last day");
  });

  it("a turn shows where the number stood before the move it is giving back", () => {
    const html = renderToStaticMarkup(<RippleStorylineCard storyline={GIVEN_BACK_STORY} />);
    const words = text(html);
    expect(words).toContain("Reversing");
    expect(words).toContain("41%");
    expect(words).toContain("from 58%");
    expect(words).toContain("▼ 17");
    expect(words.match(/Was 40% a day ago/g)).toHaveLength(1);
    expect(html).toContain(
      'aria-label="Will the Tidewater bridge reopen before June?: 58% to 41%. Down 17 points in the last 6 hours. It was 40% a day ago."',
    );
  });

  it("only a turn prints an earlier number", () => {
    for (const storyline of [TEAM_STORY, FALLING_STORY, TURNING_STORY]) {
      expect(text(renderToStaticMarkup(<RippleStorylineCard storyline={storyline} />))).not.toMatch(/\bWas \d/);
    }
    // A rise or fall that somehow carries the two fields still prints nothing.
    const stray: RippleStoryline = {
      ...FALLING_STORY,
      lead: { ...FALLING_STORY.lead, earlier_percent: 40, earlier_hours: 24 },
    };
    expect(text(renderToStaticMarkup(<RippleStorylineCard storyline={stray} />))).not.toMatch(/\bWas \d/);
  });

  it("does not print Yes as if it were a name", () => {
    const html = renderToStaticMarkup(<RippleStorylineCard storyline={FALLING_STORY} />);
    expect(text(html)).not.toMatch(/\bYes\b/);
    expect(html).toContain(
      'aria-label="Will the transit plan pass this year?: 61% to 38%. Down 23 points in the last hour."',
    );
  });
});

describe("the strip's states", () => {
  it("draws every storyline it was given, in the order given", () => {
    const html = renderToStaticMarkup(
      <BreakingRipplesView data={answer([TEAM_STORY, FALLING_STORY, TURNING_STORY])} />,
    );
    const words = text(html);
    expect(words).toContain("Moving now");
    expect(html.match(/<article/g)).toHaveLength(3);
    expect(words.indexOf("League champion")).toBeLessThan(words.indexOf("Will the transit plan pass"));
    expect(words.indexOf("Will the transit plan pass")).toBeLessThan(words.indexOf("Best Picture winner"));
    expect(html).not.toContain('role="alert"');
  });

  it("an honest empty answer says so in one line", () => {
    const html = renderToStaticMarkup(<BreakingRipplesView data={answer([])} />);
    expect(text(html)).toBe("Moving now No market has moved sharply in the last day.");
    expect(html).not.toContain("<article");
    expect(html).not.toContain('role="alert"');
  });

  it("a failed read is drawn as a failure with a way to retry", () => {
    const html = renderToStaticMarkup(
      <BreakingRipplesView error={new Error("503")} onRetry={() => undefined} />,
    );
    expect(html).toContain('role="alert"');
    expect(text(html)).toContain("Couldn't load what's moving.");
    expect(text(html)).toContain("Try again");
    expect(text(html)).not.toMatch(/No market has moved/);
    expect(html).not.toContain("<article");
  });

  it("a failed refresh keeps the last good answer on screen", () => {
    const html = renderToStaticMarkup(
      <BreakingRipplesView data={answer([TEAM_STORY])} error={new Error("503")} />,
    );
    expect(html).toContain("<article");
    expect(html).not.toContain('role="alert"');
  });

  it("while the first read is out it says it is checking", () => {
    const html = renderToStaticMarkup(<BreakingRipplesView isLoading />);
    expect(text(html)).toBe("Moving now Checking what has moved…");
    expect(html).not.toContain('role="alert"');
  });

  it("with nothing to say it draws nothing at all", () => {
    expect(renderToStaticMarkup(<BreakingRipplesView />)).toBe("");
  });
});

describe("the reader behind the strip", () => {
  beforeEach(() => {
    swrCalls.length = 0;
  });

  it("asks every two minutes and keys the answer by its limit", () => {
    swrState = { data: answer([TEAM_STORY]), error: undefined, isLoading: false };
    const html = renderToStaticMarkup(<BreakingRipplesStrip limit={4} />);
    expect(html).toContain("<article");
    expect(swrCalls).toHaveLength(1);
    expect(swrCalls[0][0]).toEqual(["moving-now", 4]);
    expect(swrCalls[0][2]).toEqual({ refreshInterval: 120000 });
  });

  it("passes a failure through as a failure", () => {
    swrState = { data: undefined, error: new Error("503"), isLoading: false };
    const html = renderToStaticMarkup(<BreakingRipplesStrip />);
    expect(html).toContain('role="alert"');
    expect(swrCalls[0][0]).toEqual(["moving-now", 6]);
  });
});

describe("house rules", () => {
  const everything = [
    renderToStaticMarkup(
      <BreakingRipplesView
        data={answer([TEAM_STORY, FALLING_STORY, TURNING_STORY, GIVEN_BACK_STORY, NAMED_IN_THE_FOLD_STORY])}
      />,
    ),
    renderToStaticMarkup(<BreakingRipplesView data={answer([])} />),
    renderToStaticMarkup(<BreakingRipplesView error={new Error("x")} onRetry={() => undefined} />),
    renderToStaticMarkup(<BreakingRipplesView isLoading />),
  ].join("\n");

  it("uses only the light design tokens for colour", () => {
    const classes = (everything.match(/class="[^"]*"/g) ?? []).join(" ");
    expect(classes).not.toMatch(/dark:/);
    expect(everything).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
    expect(everything).not.toMatch(/style="/);
    const coloured = classes.match(/\b(?:bg|text|border|divide)-[a-z]+-[a-z0-9-]+/g) ?? [];
    const allowed = /^(?:bg-surface-(?:card|deep|elevated)|text-text-(?:primary|secondary|secondary-strong|muted|inverse)|text-accent-(?:brand|danger)|border-surface-border|divide-surface-border)$/;
    expect(coloured.filter((name) => !allowed.test(name))).toEqual([]);
  });

  it("keeps to the product's words", () => {
    const words = text(everything);
    expect(words).not.toMatch(/\bquestions?\b/i);
    expect(words).not.toMatch(/\bodds\b|\bbets?\b|\bwager|\bprice|\bblend|\bstale\b|\bvenues?\b/i);
    expect(words).not.toMatch(/[+−-]\d{3,}/);
    expect(words).not.toMatch(/\$/);
    expect(words).not.toMatch(/because|due to|thanks to|caused|driven by|on news/i);
  });

  it("prints every percent as a whole number", () => {
    expect(text(everything)).not.toMatch(/\d\.\d+%/);
  });
});
