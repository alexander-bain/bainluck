/** @jest-environment jsdom */
/**
 * #16662: Your Probability Radar & Taste Profile, on My Stuff, after a game and
 * after a round of pairs.
 *
 * What these hold down:
 *  - Closed, the card leads with the most specific thing the server says about this person,
 *    then what they are good at and keep missing, then the open markets picked for them
 *    and why, then how far the next edition is and one thing to do next. No words that
 *    need explaining, and never a page that is closed to them.
 *  - A strength or a blind spot is never shown without its count, a pick only ever leads
 *    to a market's own page, and an open market never reads 0% or 100%.
 *  - A part the server did not send, or sent misshapen, is left out. Nothing breaks.
 *  - What is left on the bar and the rule under it are the server's, word for word, on
 *    all three pages.
 *  - Numbers from few guesses say it is too early to say, never a strength.
 *  - A radar that could not be read says so. It is never drawn as an empty one,
 *    and a signed-out visitor is shown nothing.
 *  - The page asks the server to add an edition only when the read says to.
 *
 * Every name, market and number is made up.
 */
import fs from "fs";
import path from "path";
import { TextEncoder as NodeTextEncoder } from "util";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import ProbabilityRadarCard, { ProbabilityRadarCardView } from "@/components/radar/ProbabilityRadarCard";
import RadarProgressStrip, { RadarProgressStripView } from "@/components/radar/RadarProgressStrip";
import { useProbabilityRadar, type RadarState } from "@/hooks/useProbabilityRadar";
import { ALL_COPY_BANS, FUTURE_PROMISE_BANS, findBannedCopy } from "@/lib/copyBans";
import {
  coinWords,
  edgesOf,
  isRadar,
  leadOf,
  leanWords,
  openChance,
  picksOf,
  takeawayOf,
  type ProbabilityRadar,
} from "@/lib/probabilityRadar";

import { EDITION_1_THIN, EDITION_2, EDITION_RICH, LOCKED_FRIEND, LOCKED_READER } from "../fixtures/probabilityRadar16662";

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
  window.localStorage.clear();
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

const copyOf = (radar: ProbabilityRadar) => JSON.parse(JSON.stringify(radar)) as ProbabilityRadar;
const all = (id: string, within: ParentNode = host) =>
  Array.from(within.querySelectorAll<HTMLElement>(`[data-testid="${id}"]`));

/** What the closed card's bars say, top to bottom: "You 75% right". */
const bars = () => Array.from(host.querySelectorAll('[data-testid="radar-bar"]')).map(words);
/** How many things on the card are drawn as its one big button. */
const bigButtons = (within: ParentNode) =>
  Array.from(within.querySelectorAll("a, button")).filter((el) => el.className.includes("bg-text-primary")).map(words);

describe("the card on My Stuff, before the first edition", () => {
  test("says what it is for, how far along it is, and the one thing to do next", () => {
    draw(<ProbabilityRadarCardView state={ready(LOCKED_FRIEND)} />);
    const card = get("probability-radar-card");
    expect(card.id).toBe("probability-radar");
    expect(words(card.querySelector("h2"))).toBe("Your Probability Radar");
    expect(words(get("radar-takeaway-title"))).toBe("Can you beat a coin flip?");
    expect(bars()).toEqual(["You?", "A coin flip50% right"]);
    expect(words(get("radar-takeaway"))).toContain("This card shows how often your guesses are right");
    expect(words(get("radar-progress"))).toBe("Your first edition2 pairs to goGrade 6 pairs to get it.");
    expect(bar()?.getAttribute("aria-valuenow")).toBe("67");
    expect(bar()?.getAttribute("aria-label")).toBe("Your first edition");
    expect(bar()?.getAttribute("aria-valuetext")).toBe("2 pairs to go");
    expect(bigButtons(card)).toEqual(["Grade 2 more pairs"]);
    expect(words(get("radar-steps"))).toBe("Grade 2 more pairsor play today's Daily");
    expect(hrefs(get("radar-steps")).map(([, href]) => href)).toEqual(["/grade", "/guess"]);
    // Nothing to open, and no number that was never worked out.
    expect(maybe("radar-open")).toBeNull();
    expect(maybe("radar-edition-badge")).toBeNull();
  });

  test("a reader the grading page is closed to is only offered the game", () => {
    draw(<ProbabilityRadarCardView state={ready(LOCKED_READER)} />);
    const card = get("probability-radar-card");
    expect(words(card)).not.toMatch(/pairs|grade/i);
    expect(hrefs(card)).toEqual([["Play today's Daily", "/guess"]]);
    expect(words(get("radar-progress"))).toBe("Your first edition1 game to goFinish one game to get it.");
  });
});

describe("the card on My Stuff, with an edition", () => {
  test("closed: one sentence, one bar to the next edition, one button", () => {
    draw(<ProbabilityRadarCardView state={ready(EDITION_2)} />);
    expect(words(get("radar-edition-badge"))).toBe("Edition 2");
    expect(words(get("radar-takeaway-title"))).toBe("You're best at movies, TV and music.");
    expect(bars()).toEqual(["You75% right", "A coin flip50% right"]);
    expect(words(get("radar-takeaway"))).toContain("From 12 guesses on movies, TV and music.");
    expect(words(get("radar-progress"))).toBe("Your next edition2 pairs to goYou get fresh numbers every 6 pairs.");
    expect(bar()?.getAttribute("aria-label")).toBe("Your next edition");
    expect(bigButtons(get("probability-radar-card"))).toEqual(["Grade 2 more pairs"]);
    // Beside the three open markets, every other number waits until it is asked for.
    expect(words(get("probability-radar-card")).match(/\d+%/g)).toEqual(["75%", "50%", "41%", "38%", "57%"]);
    expect(get("radar-open").getAttribute("aria-expanded")).toBe("false");
    expect(get("radar-details").hidden).toBe(true);
    expect(maybe("radar-accuracy")).toBeNull();
    expect(maybe("radar-scout-report")).toBeNull();
  });

  test("an edition added on this visit is marked new", () => {
    draw(<ProbabilityRadarCardView state={ready(EDITION_2, 2)} />);
    expect(words(get("radar-edition-badge"))).toBe("New edition");
  });

  test("the bar that is behind is not drawn as a win", () => {
    const behind = JSON.parse(JSON.stringify(EDITION_2)) as ProbabilityRadar;
    behind.edition!.takeaway = { title: "A coin flip is ahead, for now.", bars: [{ label: "You", percent: 30, word: "right" }, { label: "A coin flip", percent: 50, word: "right" }], basis: "From 20 guesses." };
    const mine = () => host.querySelector('[data-testid="radar-bar"] [style]')!.className;
    draw(<ProbabilityRadarCardView state={ready(behind)} />);
    expect(mine()).toContain("bg-accent-warning");
    draw(<ProbabilityRadarCardView state={ready(EDITION_2)} />);
    expect(mine()).toContain("bg-accent-brand");
  });

  test("open: every number with its count, and what moved since the last edition", () => {
    draw(<ProbabilityRadarCardView state={ready(EDITION_2)} />);
    expect(words(get("radar-open"))).toContain("See all my numbers");
    click(get("radar-open"));
    expect(words(get("radar-open"))).toContain("Hide my numbers");
    expect(get("radar-open").getAttribute("aria-expanded")).toBe("true");
    expect(get("radar-open").getAttribute("aria-controls")).toBe(get("radar-details").id);
    expect(get("radar-details").hidden).toBe(false);

    expect(words(get("radar-scout-report"))).toBe(EDITION_2.edition!.scout.text);
    expect(words(get("radar-delta"))).toBe("Since Edition 1, you went from 39% to 48% right on sports.");
    expect(words(get("radar-accuracy"))).toContain("Right means you picked the likelier side.");
    expect(words(get("radar-accuracy-screen"))).toBe("Movies, TV and music75%25 points ahead of a coin flip · 12 guesses");
    expect(words(get("radar-accuracy-sports"))).toBe("Sports48%2 points behind a coin flip · 23 guesses");
    expect(words(get("radar-bias-long_shots"))).toBe("Long shots14 points too highChance under 25% · 9 guesses");
    expect(words(get("radar-bias-favorites"))).toBe("Favorites12 points too lowChance 75% and up · 7 guesses");
    expect(words(get("radar-bias-underdogs"))).toBe("UnderdogsAbout rightChance 25% to 49% · 11 guesses");
    expect(words(get("radar-taste-world"))).toBe("World and money82%You called 9 of 11 fun");
    // The open markets are already on the closed card. They are not said twice.
    expect(all("radar-picks")).toHaveLength(1);
    expect(get("radar-details").querySelector("a")).toBeNull();

    click(get("radar-open"));
    expect(get("radar-details").hidden).toBe(true);
    expect(maybe("radar-accuracy")).toBeNull();
  });

  test("few guesses say it is too early, never a strength or a lean", () => {
    draw(<ProbabilityRadarCardView state={ready(EDITION_1_THIN)} startOpen />);
    expect(words(get("radar-accuracy-sports"))).toBe("Sports100%Too early to say · 2 guesses so far");
    expect(words(get("radar-bias-likely"))).toBe("Likely thingsToo early to sayChance 50% to 74% · 2 guesses so far");
    draw(<ProbabilityRadarCardView state={ready(EDITION_2)} startOpen />);
    expect(words(get("radar-taste-tech"))).toBe("Space and tech0%Too early to say · 3 cards so far");
  });

  test("a first edition from one Daily claims nothing it has not measured", () => {
    draw(<ProbabilityRadarCardView state={ready(EDITION_1_THIN, 1)} startOpen />);
    expect(words(get("radar-takeaway"))).toBe(
      "You're just getting started.You75% rightA coin flip50% rightFrom 4 guesses so far.",
    );
    expect(bigButtons(get("probability-radar-card"))).toEqual(["Play the Rodeo"]);
    // Grading is closed to this reader: no taste section and no way in.
    expect(maybe("radar-taste")).toBeNull();
    expect(maybe("radar-picks")).toBeNull();
    expect(maybe("radar-edges")).toBeNull();
    expect(maybe("radar-delta")).toBeNull();
    expect(host.querySelector('a[href="/grade"]')).toBeNull();
    expect(words(get("probability-radar-card"))).not.toMatch(/[—–]|NaN|undefined|null/);
    // The plain report only repeats what is already above it.
    expect(maybe("radar-scout-report")).toBeNull();
  });
});

describe("the specific things: the lead, the strengths, the blind spots", () => {
  test("the card is read in this order: the lead, the pills, the markets, the next edition, the rest", () => {
    draw(<ProbabilityRadarCardView state={ready(EDITION_RICH)} />);
    const order = ["radar-takeaway", "radar-edges", "radar-picks", "radar-progress", "radar-steps", "radar-open"];
    const drawn = Array.from(host.querySelectorAll("[data-testid]"))
      .map((el) => el.getAttribute("data-testid")!)
      .filter((id) => order.includes(id));
    expect(drawn).toEqual(order);
    expect(bigButtons(get("probability-radar-card"))).toEqual(["Grade 2 more pairs"]);
  });

  test("the lead comes first, with its bars and what it rests on, and the takeaway is not said too", () => {
    draw(<ProbabilityRadarCardView state={ready(EDITION_RICH)} />);
    expect(words(get("radar-takeaway"))).toBe(
      "You're strong on awards shows. You guess long shots too high.You88% rightA coin flip50% rightRight on 7 of 8. Long shots: 14 points too high on average, over 9 guesses.",
    );
    expect(words(get("probability-radar-card"))).not.toContain("You're best at movies, TV and music.");
  });

  const LEAD = EDITION_RICH.edition!.lead!;
  test.each([
    ["none sent", undefined],
    ["null, for an account with little to go on", null],
    ["a bare sentence", LEAD.title],
    ["no title", { ...LEAD, title: " " }],
    ["nothing it rests on", { ...LEAD, basis: "" }],
    ["no bars", { ...LEAD, bars: undefined }],
    ["a bar that is not one", { ...LEAD, bars: [{ label: "You", percent: "88", word: "right" }] }],
    ["a bar that is nothing", { ...LEAD, bars: [null] }],
    ["a bar longer than all of it", { ...LEAD, bars: [{ label: "You", percent: 880, word: "right" }] }],
    ["a bar below nothing", { ...LEAD, bars: [{ label: "You", percent: -1, word: "right" }] }],
  ])("a lead that is not whole (%s) falls back to the takeaway", (_name, lead) => {
    const radar = copyOf(EDITION_RICH);
    radar.edition!.lead = lead as never;
    expect(leadOf(radar.edition!)).toEqual(EDITION_2.edition!.takeaway);
    draw(<ProbabilityRadarCardView state={ready(radar)} />);
    expect(words(get("radar-takeaway-title"))).toBe("You're best at movies, TV and music.");
  });

  test("a perfect score stays on one line", () => {
    const radar = copyOf(EDITION_RICH);
    radar.edition!.lead!.bars[0].percent = 100;
    draw(<ProbabilityRadarCardView state={ready(radar)} />);
    const said = all("radar-bar").map((bar) => bar.querySelector("dd")!.lastElementChild!);
    expect(words(said[0])).toBe("100% right");
    expect(said.every((number) => number.classList.contains("whitespace-nowrap"))).toBe(true);
  });

  test("a bar's number is a whole one, and a bar with none yet keeps none", () => {
    const radar = copyOf(EDITION_RICH);
    radar.edition!.lead!.bars = [{ label: "You", percent: 87.5, word: "right" }, { label: "A coin flip", percent: null, word: "right" }];
    expect(leadOf(radar.edition!).bars.map((bar) => bar.percent)).toEqual([88, null]);
    draw(<ProbabilityRadarCardView state={ready(radar)} />);
    expect(words(get("radar-takeaway"))).not.toContain("87.5");
  });

  test("with no lead and no takeaway, the report leads as before", () => {
    const edition = { ...EDITION_RICH.edition!, lead: null, takeaway: undefined };
    expect(leadOf(edition)).toEqual({ title: edition.scout.text, bars: [], basis: "" });
  });

  test("every pill has its name and its count, under words that say which kind it is", () => {
    draw(<ProbabilityRadarCardView state={ready(EDITION_RICH)} />);
    const said = (id: string) => [words(get(id).querySelector("h3")), ...all("radar-edge", get(id)).map(words)];
    expect(said("radar-strengths")).toEqual([
      "Strengths",
      "Awards showsRight on 7 of 8",
      "Head to headRight on 9 of 12",
      "Favorites6 points off on average · 9 guesses",
    ]);
    expect(said("radar-blind-spots")).toEqual([
      "Blind spots",
      "Long shots14 points too high on average · 9 guesses",
      "BasketballRight on 3 of 11",
    ]);
  });

  test("only one kind sent: the other's heading is not drawn over nothing", () => {
    const radar = copyOf(EDITION_RICH);
    radar.edition!.specific_edges = [];
    draw(<ProbabilityRadarCardView state={ready(radar)} />);
    expect(maybe("radar-strengths")).toBeNull();
    expect(words(get("radar-edges"))).toMatch(/^Blind spots/);
  });

  const GOOD = { key: "area:awards", label: "Awards shows", line: "Right on 7 of 8", picks: 8 };
  test.each([
    ["fewer than five guesses", { ...GOOD, picks: 4 }],
    ["no count behind it", { ...GOOD, picks: undefined }],
    ["a count that is not a number", { ...GOOD, picks: "8" }],
    ["no line", { ...GOOD, line: undefined }],
    ["an empty line", { ...GOOD, line: "  " }],
    ["no name", { ...GOOD, label: null }],
    ["not an edge", "Awards shows"],
    ["nothing", null],
  ])("a claim that cannot be backed up (%s) is dropped, and its neighbours stay", (_name, bad) => {
    const radar = copyOf(EDITION_RICH);
    radar.edition!.specific_edges = [bad as never, { ...GOOD, key: "area:ok", label: "Kept", picks: 5 }];
    radar.edition!.blind_spots = [bad as never];
    const { strengths, blindSpots } = edgesOf(radar.edition!);
    expect(strengths.map((edge) => edge.label)).toEqual(["Kept"]);
    expect(blindSpots).toEqual([]);
    draw(<ProbabilityRadarCardView state={ready(radar)} />);
    expect(words(get("radar-edges"))).toBe("StrengthsKeptRight on 7 of 8");
  });

  test("a claim sent twice is made once, and does not push another out", () => {
    const radar = copyOf(EDITION_RICH);
    const more = ["b", "c", "d"].map((key) => ({ ...GOOD, key, label: key }));
    radar.edition!.specific_edges = [GOOD, GOOD, ...more];
    expect(edgesOf(radar.edition!).strengths.map((edge) => edge.key)).toEqual([GOOD.key, "b", "c"]);
  });

  test.each([[undefined], [null], ["x"], [7], [{}], [{ 0: GOOD, length: 1 }], [[]], [[[GOOD]]]])(
    "strengths and blind spots that are not lists of them (%j): no pills, and the rest stands",
    (sent) => {
      const radar = copyOf(EDITION_RICH);
      radar.edition!.specific_edges = sent as never;
      radar.edition!.blind_spots = sent as never;
      expect(isRadar(radar)).toBe(true);
      draw(<ProbabilityRadarCardView state={ready(radar)} startOpen />);
      expect(maybe("radar-edges")).toBeNull();
      expect(words(get("probability-radar-card"))).not.toMatch(/Strengths|Blind spots|NaN|undefined|null/);
      expect(words(get("radar-takeaway-title"))).toBe(LEAD.title);
      expect(all("radar-pick")).toHaveLength(3);
    },
  );
});

describe("on your radar: the open markets", () => {
  const WHY = "Why it's on your radar";
  const withPicks = (...changes: Record<string, unknown>[]) => {
    const radar = copyOf(EDITION_RICH);
    radar.wheelhouse = radar.wheelhouse.map((market, i) => ({ ...market, ...changes[i] }) as never);
    return radar;
  };
  /** A pick's words without the arrow, which nobody hears. */
  const pickWords = (el: HTMLElement) => {
    const copy = el.cloneNode(true) as HTMLElement;
    copy.querySelectorAll("[aria-hidden]").forEach((arrow) => arrow.remove());
    return words(copy);
  };

  test("closed, each has its market, answer, chance and why, in the server's order", () => {
    draw(<ProbabilityRadarCardView state={ready(EDITION_RICH)} />);
    expect(get("radar-open").getAttribute("aria-expanded")).toBe("false");
    expect(words(get("radar-picks").querySelector("h3"))).toBe("On your radar");
    expect(all("radar-pick").map(pickWords)).toEqual([
      `Who wins Best Picture at the Larkmoor Awards?Paper Kingdom41%${WHY} Up 9 points in the last day. You got 7 of 8 right on awards shows.`,
      `Will Velta Cloud launch its moon lander this year?Chance of yes12%${WHY} You guess long shots 14 points too high on average. This is one.`,
      `Who wins the Larkmoor mayoral race?Mara Quill57%${WHY} You called 9 of 11 cards on world affairs fun.`,
    ]);
  });

  test("the whole row is the link, and big enough for a thumb", () => {
    draw(<ProbabilityRadarCardView state={ready(EDITION_RICH)} />);
    const rows = all("radar-pick");
    expect(rows.map((row) => [row.tagName, row.getAttribute("href")])).toEqual([
      ["A", "/futures/9101"],
      ["A", "/futures/9102"],
      ["A", "/futures/9103"],
    ]);
    for (const row of rows) expect(row.className.split(" ")).toEqual(expect.arrayContaining(["min-h-[44px]", "w-full"]));
  });

  test("a server that does not say why: the market is drawn without the note", () => {
    draw(<ProbabilityRadarCardView state={ready(EDITION_2)} />);
    expect(all("radar-pick").map(pickWords)).toEqual([
      "Who wins Best Picture at the Larkmoor Awards?Paper Kingdom41%",
      "Will Velta Cloud launch its moon lander this year?Chance of yes38%",
      "Who wins the Larkmoor mayoral race?Mara Quill57%",
    ]);
    draw(<ProbabilityRadarCardView state={ready(withPicks({ why: "" }, { why: 7 }))} />);
    expect(all("radar-pick-why")).toHaveLength(1);
  });

  test.each([
    ["https://elsewhere.example.test/futures/9101"],
    ["//elsewhere.example.test"],
    ["javascript:alert(1)"],
    ["/futures/9101/../../admin"],
    ["/futures/9101?next=x"],
    ["/futures/"],
    ["/events/9101"],
    ["futures/9101"],
    [""],
    [null],
    [9101],
  ])("an address that is not a market's own page (%j) is never drawn", (href) => {
    draw(<ProbabilityRadarCardView state={ready(withPicks({ href }))} startOpen />);
    expect(hrefs(get("radar-picks")).map(([, to]) => to)).toEqual(["/futures/9102", "/futures/9103"]);
    expect(words(host)).not.toContain("Best Picture");
  });

  test.each([
    [{ title: "" }],
    [{ title: null }],
    [{ percent: "41" }],
    [{ percent: null }],
    [{ percent: undefined }],
    [{ percent: Infinity }],
    [{ percent: 410 }],
    [{ percent: -4 }],
    // The number is this answer's. With the answer unreadable it must not turn into "yes".
    [{ answer: "" }],
    [{ answer: 7 }],
    [{ answer: ["Paper Kingdom"] }],
    [{ answer: undefined }],
  ])(
    "a market that is missing a part (%j) is left out",
    (change) => {
      expect(picksOf(withPicks(change)).map((pick) => pick.href)).toEqual(["/futures/9102", "/futures/9103"]);
    },
  );

  test("a list with things in it that are not markets draws the ones that are", () => {
    const radar = copyOf(EDITION_RICH);
    radar.wheelhouse = [null, "x", [], ...radar.wheelhouse] as never;
    expect(picksOf(radar)).toHaveLength(3);
  });

  test("a market sent twice is drawn once, and does not push another out", () => {
    const radar = copyOf(EDITION_RICH);
    const [first, ...others] = radar.wheelhouse;
    radar.wheelhouse = [first, { ...first }, { ...first }, ...others];
    expect(picksOf(radar).map((pick) => pick.href)).toEqual(["/futures/9101", "/futures/9102", "/futures/9103"]);
  });

  test("an open market never reads 100% or 0%", () => {
    expect([101, 100, 99, 50, 1, 0, -1].map(openChance)).toEqual([">99%", ">99%", "99%", "50%", "1%", "<1%", "<1%"]);
    expect([99.6, 99.4, 41.4, 0.6, 0.4].map(openChance)).toEqual([">99%", "99%", "41%", "1%", "<1%"]);
    draw(<ProbabilityRadarCardView state={ready(withPicks({ percent: 100 }, { percent: 0 }))} />);
    const said = words(get("radar-picks"));
    expect(said).toContain("Paper Kingdom>99%");
    expect(said).toContain("Chance of yes<1%");
    expect(said).not.toMatch(/100%|(?<!\d)0%/);
  });

  test("no picks: no heading over nothing, and the pills still stand", () => {
    const radar = copyOf(EDITION_RICH);
    radar.wheelhouse = [];
    draw(<ProbabilityRadarCardView state={ready(radar)} startOpen />);
    expect(maybe("radar-picks")).toBeNull();
    expect(words(host)).not.toContain("On your radar");
    expect(all("radar-edge")).toHaveLength(5);
  });
});

describe("a server from before the plain-words card", () => {
  // The website and the server go live minutes apart.
  const older = (radar: ProbabilityRadar): ProbabilityRadar => {
    const copy = copyOf(radar);
    delete copy.edition?.takeaway;
    delete copy.progress.count;
    copy.progress.steps.forEach((step) => delete step.button);
    return copy;
  };

  test("its report leads, with the share done and a button for each way", () => {
    const radar = older(EDITION_2);
    expect(isRadar(radar)).toBe(true);
    draw(<ProbabilityRadarCardView state={ready(radar)} />);
    expect(words(get("radar-takeaway"))).toBe(EDITION_2.edition!.scout.text);
    expect(words(get("radar-progress-count"))).toBe("67%");
    expect(words(get("radar-steps"))).toBe("Grade pairsor play today's Daily");
    expect(maybe("radar-edges")).toBeNull();
    expect(all("radar-pick")).toHaveLength(3);
    expect(maybe("radar-pick-why")).toBeNull();
  });

  test.each([[undefined], [null], ["You're best at sports."], [{ title: "You're best at sports." }], [{ bars: [] }]])(
    "a takeaway that is not one (%j) is never drawn",
    (sent) => {
      const edition = { ...EDITION_2.edition!, takeaway: sent as never };
      expect(takeawayOf(edition)).toEqual({ title: edition.scout.text, bars: [], basis: "" });
    },
  );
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
    expect(maybe("radar-takeaway")).toBeNull();
    expect(bar()).toBeNull();
    click(alert!.querySelector("button")!);
    expect(retry).toHaveBeenCalledTimes(1);
  });

  const room = () => get("probability-radar-card").className.match(/\S*min-h-\S+/g);

  test("loading: a placeholder that takes the same room as the closed card", () => {
    draw(<ProbabilityRadarCardView state={{ status: "loading" }} />);
    expect(host.querySelector('[role="status"]')?.getAttribute("aria-label")).toBe("Loading your Probability Radar");
    expect(bar()).toBeNull();
    const waiting = room();
    expect(waiting).toHaveLength(2);
    for (const radar of [LOCKED_READER, LOCKED_FRIEND, EDITION_1_THIN]) {
      draw(<ProbabilityRadarCardView state={ready(radar)} />);
      expect(room()).toEqual(waiting);
    }
  });

  test("loading again: it takes the room the last radar took in this browser", () => {
    const wait = () => draw(<ProbabilityRadarCardView key={Math.random()} state={{ status: "loading" }} />);
    wait();
    const rooms = [String(room())];
    for (const radar of [EDITION_2, EDITION_RICH, EDITION_1_THIN]) {
      draw(<ProbabilityRadarCardView state={ready(radar)} />);
      const taken = room();
      wait();
      expect(room()).toEqual(taken);
      rooms.push(String(taken));
    }
    // Nothing, then picks, then picks and pills: three rooms, and back to the first.
    expect(new Set(rooms).size).toBe(3);
    expect(rooms[3]).toBe(rooms[0]);
    // What it keeps is one word that says nothing about anybody.
    draw(<ProbabilityRadarCardView state={ready(EDITION_RICH)} />);
    expect({ ...window.localStorage }).toEqual({ bainluck_radar_room: "full" });
  });

  test("what this browser remembers is read after the first draw, so both first draws agree", () => {
    // The server renderer wants an encoder that jsdom does not have.
    Object.assign(globalThis, { TextEncoder: globalThis.TextEncoder ?? NodeTextEncoder });
    const { renderToString } = jest.requireActual<typeof import("react-dom/server")>("react-dom/server");
    const first = () => renderToString(<ProbabilityRadarCardView state={{ status: "loading" }} />);
    const fresh = first();
    window.localStorage.setItem("bainluck_radar_room", "full");
    const noise = jest.spyOn(console, "error").mockImplementation(() => {});
    try {
      expect(first()).toBe(fresh);
    } finally {
      noise.mockRestore();
    }
  });

  test("a browser that keeps nothing, or something odd, still draws the card", () => {
    window.localStorage.setItem("bainluck_radar_room", "constructor");
    draw(<ProbabilityRadarCardView state={{ status: "loading" }} />);
    expect(room()).toHaveLength(2);
    const off = () => {
      throw new Error("storage is off");
    };
    const spies = [jest.spyOn(Storage.prototype, "getItem"), jest.spyOn(Storage.prototype, "setItem")];
    spies.forEach((spy) => spy.mockImplementation(off));
    try {
      draw(<ProbabilityRadarCardView key="wait" state={{ status: "loading" }} />);
      expect(room()).toHaveLength(2);
      draw(<ProbabilityRadarCardView key="read" state={ready(EDITION_RICH)} />);
      expect(all("radar-pick")).toHaveLength(3);
      expect(spies[0]).toHaveBeenCalled();
      expect(spies[1]).toHaveBeenCalled();
    } finally {
      spies.forEach((spy) => spy.mockRestore());
    }
  });
});

describe("the strip after a game and after a round of pairs", () => {
  test.each([
    ["game", EDITION_2, "You're best at movies, TV and music.", "See all my numbers"],
    ["grade", EDITION_2, "You're best at movies, TV and music.", "See all my numbers"],
    ["game", LOCKED_READER, "Can you beat a coin flip?", "See your radar"],
    ["grade", LOCKED_FRIEND, "Can you beat a coin flip?", "See your radar"],
  ] as const)("after a %s: the takeaway, the bar, the server's words and the way to the card", (surface, radar, status, link) => {
    draw(<RadarProgressStripView surface={surface} state={ready(radar)} />);
    const strip = get(`radar-strip-${surface}`);
    expect(words(strip.querySelector("h2"))).toBe("Your Probability Radar");
    expect(words(get("radar-strip-status", strip))).toBe(status);
    expect(words(get("radar-progress-count", strip))).toBe(radar.progress.count);
    expect(words(get("radar-progress-line", strip))).toBe(radar.progress.line);
    expect(bar(strip)?.getAttribute("aria-valuenow")).toBe(String(radar.progress.percent));
    expect(hrefs(strip)).toEqual([[link, "/my-stuff#probability-radar"]]);
  });

  test("an edition this game or round just earned is announced, with what it says", () => {
    draw(<RadarProgressStripView surface="grade" state={ready(EDITION_1_THIN, 1)} />);
    const strip = get("radar-strip-grade");
    expect(words(strip.querySelector("h2"))).toBe("New: Edition 1 of your Probability Radar");
    expect(words(get("radar-strip-status", strip))).toBe("You're just getting started.");
    // The bar is already the next edition's.
    expect(words(get("radar-progress", strip))).toContain("Your next edition10 guesses to go");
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

describe("the words for a number", () => {
  test.each([
    [{ points: 14, lean: "high" }, "14 points too high"],
    [{ points: -1, lean: "low" }, "1 point too low"],
    [{ points: 2, lean: "close" }, "About right"],
    [{ points: 0, lean: "close" }, "About right"],
  ] as const)("a guess %j reads %s", (bucket, expected) => {
    expect(leanWords(bucket)).toBe(expected);
  });

  test("a topic is ahead of a coin flip, behind it, or even with it", () => {
    expect([coinWords(25), coinWords(-2), coinWords(1), coinWords(0)]).toEqual([
      "25 points ahead of a coin flip",
      "2 points behind a coin flip",
      "1 point ahead of a coin flip",
      "Even with a coin flip",
    ]);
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
    for (const radar of [EDITION_RICH, EDITION_2, EDITION_1_THIN, LOCKED_FRIEND, LOCKED_READER]) expect(isRadar(radar)).toBe(true);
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
    ["app/guess/DailyResults.tsx", 'surface="game"'],
    ["app/guess/ShowdownGame.tsx", 'surface="game"'],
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
    const text = source("app/guess/DailyResults.tsx").replace(/\s+/g, " ");
    expect(text).toContain(
      "myStats?.recent_plays?.some((play) => play.day === pack.id) && ( <RadarProgressStrip surface=\"game\"",
    );
  });

  test("Showdown reads again after each round saved to the account", () => {
    const text = source("app/guess/ShowdownGame.tsx").replace(/\s+/g, " ");
    expect(text).toContain('phase === "final" && auth?.isAuthenticated && ( <RadarProgressStrip surface="game" refreshKey={savedRounds} />');
    expect(text.match(/setSavedRounds\(\(n\) => n \+ 1\)/g)).toHaveLength(3);
  });
});

describe("the words on the pieces", () => {
  const pieces = ["RadarBits.tsx", "RadarInsights.tsx", "RadarProgressStrip.tsx", "ProbabilityRadarCard.tsx"];
  const runsOf = (text: string) =>
    [...text.matchAll(/"([^"\n]{6,})"|>\s*([^<>{}\n]{6,})\s*<|`([^`\n]{6,})`/g)].map((m) => m[1] ?? m[2] ?? m[3]);

  // A reader found the first card "really confusing" and did not see the point of it.
  test("none of them need explaining", () => {
    const needsExplaining = /scout report|unlock|sharpest|\blean\b|pure luck|wheelhouse|taste radar|world's number/i;
    // "Sharp" and "edge" are on the site's own list of betting words (readerWords14670).
    // That list reads this repo's pages, not what a server sends, so it is asked for here.
    const betting = /\b(?:sharp|edges?|bets?|betting|odds|stakes?|wagers?|payouts?|parlays?|gambl\w*|bookies?)\b/i;
    const states: RadarState[] = [EDITION_RICH, EDITION_2, EDITION_1_THIN, LOCKED_FRIEND, LOCKED_READER].flatMap((radar) => [
      ready(radar),
      ready(radar, 1),
    ]);
    for (const state of [...states, { status: "loading" } as const]) {
      draw(
        <>
          <ProbabilityRadarCardView state={state} startOpen />
          <RadarProgressStripView surface="game" state={state} />
        </>,
      );
      expect(words(host)).toContain("Your Probability Radar");
      expect(words(host)).not.toMatch(needsExplaining);
      expect(words(host)).not.toMatch(betting);
      expect(words(host)).not.toContain("\u2014");
    }
    // The check is awake: a line from the first card is caught.
    expect("Edition 3 is 67% unlocked. Grade 2 more pairs to refresh your scout report.").toMatch(needsExplaining);
    expect("You're sharp on awards shows.").toMatch(betting);
  });

  // The hosted build checks the built website against these rules. This checks the
  // same rules here, without a build: my first draft's "See what it will show" broke
  // the rule against saying what a section WILL do.
  test("break none of the site's copy rules", () => {
    const bans = [...ALL_COPY_BANS, ...FUTURE_PROMISE_BANS];
    const hits: string[] = [];
    for (const name of pieces) {
      const runs = runsOf(source(path.join("components", "radar", name)));
      expect(runs.length).toBeGreaterThan(5);
      for (const run of runs) if (findBannedCopy(run, bans).length > 0) hits.push(`${name}: ${run}`);
    }
    expect(hits).toEqual([]);
    // The check is awake: the sentence that failed in the hosted build fails here too.
    expect(findBannedCopy("See what it will show", bans).length).toBeGreaterThan(0);
  });
});

describe("light mode tokens only", () => {
  const files = ["RadarBits.tsx", "RadarInsights.tsx", "RadarProgressStrip.tsx", "ProbabilityRadarCard.tsx"].map((name) =>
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
