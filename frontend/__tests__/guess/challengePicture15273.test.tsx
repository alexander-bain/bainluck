/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

const drawn: React.ReactElement[] = [];
jest.mock("next/og", () => ({
  __esModule: true,
  ImageResponse: function ImageResponse(element: React.ReactElement) {
    drawn.push(element);
    return { status: 200 };
  },
}));
jest.mock("next/server", () => ({ __esModule: true }));

import { GET } from "@/app/guess/share-image/route";
import { challengeWords, renderQuestionShareCard } from "@/lib/guess/shareCardImage";
import type { GamePack, PackCard } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2024-07-15";
const base = (n: number) => ({
  id: `synthetic-${n}`,
  ours: false,
  topic: "Made up",
  emoji: "🪁",
  extras: [],
  short: `Short ${n}`,
  context: `Context that gives card ${n} away`,
});
const option = (name: string, percent: number) => ({ label: `The ${name}`, short: name, emoji: "🪁", percent });

const VERSUS: PackCard = { ...base(1), kind: "versus", flavor: "versus", prompt: "Which is more likely?", options: [option("kite record", 18), option("lantern parade", 71)] };
const SIDE: PackCard = { ...base(2), kind: "side", flavor: "side", prompt: "The Otters win 12 or more", answer: 84 };
const FOUR: PackCard = { ...base(3), kind: "four", flavor: "four", prompt: "A snow globe museum opens", answer: 8, options: [8, 27, 55, 83] };
const LEADER: PackCard = {
  ...base(4),
  kind: "leader",
  flavor: "leader",
  prompt: "Who wins the Synthetic Cup?",
  independent: false,
  options: [option("Quartz Foxes", 41), option("Otters", 14), option("Herons", 11), option("Lanterns", 9)],
};
const CHANCE: PackCard = {
  ...base(5),
  kind: "chance",
  flavor: "given",
  prompt: "The Otters go unbeaten",
  answer: 13,
  given: { text: "They win the opener 62% of the time", percent: 62, label: "Win the opener", answerLabel: "Unbeaten" },
  parts: [{ label: "Somebody else", percent: 37 }],
};
const COUNT: PackCard = { ...base(6), kind: "count", flavor: "count", prompt: "How many teams make it?", answer: 4, max: 9, step: 3, noun: "teams" };
const PACK: GamePack = {
  id: DAY,
  code: "p15273pic",
  asOf: "Synthetic morning",
  perRound: 5,
  steps: [{ name: "Easy", how: "Tap." }],
  topics: [],
  cards: [VERSUS, SIDE, FOUR, LEADER, CHANCE, COUNT],
};

/** One line while the longest name fits its box at that size, and two otherwise. */
const linesOf = (names: string[], size: number) =>
  Math.max(...names.map((name) => name.length)) * size * 0.56 < (names.length > 2 ? 486 : 1044) ? 1 : 2;

/** Everything a picture says, as text. */
async function wordsOn(element: React.ReactElement): Promise<string> {
  const host = document.createElement("div");
  const root = createRoot(host);
  await act(async () => root.render(element));
  const text = host.textContent ?? "";
  await act(async () => root.unmount());
  return text;
}

describe("#15273: the picture of one card sent to a friend", () => {
  it.each([
    ["versus", VERSUS, ["The kite record", "The lantern parade"]],
    ["side", SIDE, []],
    ["four", FOUR, []],
    ["leader", LEADER, ["The Herons", "The Lanterns", "The Otters", "The Quartz Foxes"]],
    ["chance", CHANCE, []],
  ] as [string, PackCard, string[]][])("asks a %s card and gives nothing away", async (_kind, card, names) => {
    const text = await wordsOn(renderQuestionShareCard(challengeWords(card)));
    expect(text).toContain(card.prompt);
    // In their own order for two, and by name for four, so the place of the favorite says nothing.
    expect(challengeWords(card).names).toEqual(names);
    for (const name of names) expect(text).toContain(name);
    // The only numbers on it are the ones in the card's own words.
    expect(text.match(/\d+/g) ?? []).toEqual(card.prompt.match(/\d+/g) ?? []);
    expect(text).not.toContain("%");
    for (const hidden of [card.context, "opener", "Somebody else", "50"]) expect(text).not.toContain(hidden);
  });

  it("keeps the two sides of a card in the order the friend will see them", () => {
    const swapped = { ...VERSUS, options: [option("zeppelin race", 70), option("apple fair", 20)] } as PackCard;
    expect(challengeWords(swapped).names).toEqual(["The zeppelin race", "The apple fair"]);
  });

  /** Every piece of text on a picture, with the style it is set in. */
  const textOn = (node: React.ReactNode): { text: string; style: React.CSSProperties }[] => {
    if (!React.isValidElement<{ children?: React.ReactNode; style?: React.CSSProperties }>(node)) return [];
    const { children, style = {} } = node.props;
    return typeof children === "string" ? [{ text: children, style }] : React.Children.toArray(children).flatMap(textOn);
  };
  const sizeOf = (card: PackCard, words: string) => {
    const found = textOn(renderQuestionShareCard(challengeWords(card))).find(({ text }) => text === words)!;
    return { size: Number(found.style.fontSize), lines: Number(found.style.lineClamp) };
  };

  it("says the challenge in a band across the foot, large enough to read in a message", () => {
    const picture = renderQuestionShareCard(challengeWords(VERSUS)) as React.ReactElement<{ children: React.ReactElement[] }>;
    const foot = picture.props.children[picture.props.children.length - 1] as React.ReactElement<{ style: React.CSSProperties }>;
    expect(foot.props.style).toMatchObject({ width: "100%", background: "#0369a1" });
    const [line] = textOn(foot);
    expect(line.text).toBe("My call is locked. Make yours before you see the number.");
    expect(line.style.color).toBe("#ffffff");
    expect(Number(line.style.fontSize)).toBeGreaterThanOrEqual(40);
  });

  // The space between the two bands, in the picture's own pixels.
  const SPACE = 630 - 108 - 90;
  const LONG = "Which synthetic harbor committee member wins the most medals at the summer games this year, and by how many more";
  const long = (size: number) => "The Grand Synthetic Harbor Lantern Company sells out every single evening of the long summer fair in the city".slice(0, size);

  it.each([
    ["a short prompt alone", SIDE, 90],
    ["a long prompt alone", { ...SIDE, prompt: LONG }, 60],
    ["two short names", VERSUS, 70],
    ["two long names under a long prompt", { ...VERSUS, prompt: LONG, options: [option(long(100), 71), option(`${long(99)}.`, 18)] }, 34],
    ["four short names", LEADER, 54],
    ["four long names under a long prompt", { ...LEADER, prompt: LONG, options: ["A", "B", "C", "D"].map((first, i) => option(`${first} ${long(38)}`, 41 - i)) }, 34],
  ] as [string, PackCard, number][])("fills the space with %s and never runs over it", (_what, card, atLeast) => {
    const { names } = challengeWords(card);
    const words = sizeOf(card, card.prompt);
    const name = names.map((one) => sizeOf(card, one));
    expect(names.length > 0 ? name[0].size : words.size).toBeGreaterThanOrEqual(atLeast);
    // At their most lines, with the boxes' own edges and the gaps between them.
    const rows = names.length > 2 ? 2 : names.length;
    const inBoxes = rows === 0 ? 0 : rows * (name[0].size * (1.14 * linesOf(names, name[0].size) + 0.1) + 24) + (rows - 1) * 12 + 14;
    expect(words.size * (1.14 * words.lines + 0.1) + inBoxes).toBeLessThanOrEqual(SPACE);
  });

  it("changes no card on the way", () => {
    const before = JSON.stringify(LEADER);
    challengeWords(LEADER);
    expect(JSON.stringify(LEADER)).toBe(before);
  });
});

describe("#15273: the address of that picture", () => {
  const realFetch = globalThis.fetch;
  const realTimeout = AbortSignal.timeout;
  let served: { pack?: unknown; card?: unknown } | null;

  const ask = async (query: string) => {
    drawn.length = 0;
    const answer = await GET({ nextUrl: new URL(`https://example.test/guess/share-image${query}`) } as unknown as Parameters<typeof GET>[0]);
    expect(answer.status).toBe(200);
    expect(drawn).toHaveLength(1);
    return wordsOn(drawn[0]);
  };

  beforeEach(() => {
    served = { pack: PACK };
    AbortSignal.timeout = () => new AbortController().signal;
    globalThis.fetch = jest.fn(async () => {
      if (served === null) throw new Error("down");
      return { ok: true, status: 200, json: async () => served } as unknown as Response;
    }) as typeof fetch;
  });

  afterEach(() => {
    globalThis.fetch = realFetch;
    AbortSignal.timeout = realTimeout;
  });

  it("draws the card the link asks for, and no card number means the first", async () => {
    expect(await ask(`?q=1&day=${DAY}&card=4`)).toContain("Who wins the Synthetic Cup?");
    expect(await ask(`?q=1&day=${DAY}`)).toContain("Which is more likely?");
  });

  it("draws the same picture whatever the sender picked", async () => {
    const plain = await ask(`?q=1&day=${DAY}&card=3`);
    expect(await ask(`?q=1&day=${DAY}&card=3&ask=2`)).toBe(plain);
  });

  it.each([
    ["a card the day doesn't have", `?q=1&day=${DAY}&card=9`],
    ["a number that isn't a card", `?q=1&day=${DAY}&card=0`],
    ["words for a number", `?q=1&day=${DAY}&card=two`],
    ["a kind of card a link can't carry", `?q=1&day=${DAY}&card=6`],
    ["another day than the one served", "?q=1&day=2024-07-14&card=2"],
    ["no day", "?q=1&card=2"],
    ["no q", `?day=${DAY}&card=2`],
  ])("falls back to the game's own picture for %s", async (_what, query) => {
    const text = await ask(query);
    expect(text).toContain("No betting.");
    expect(text).not.toContain("My call is locked");
  });

  it("falls back to the game's own picture when the server is down", async () => {
    served = null;
    expect(await ask(`?q=1&day=${DAY}&card=2`)).toContain("No betting.");
  });

  it("still draws an ad's own two-way card", async () => {
    served = { card: VERSUS };
    const text = await ask("?q=1&opener=synthetic_opener");
    expect(text).toContain("The lantern parade");
    expect(text).not.toMatch(/\d/);
  });
});
