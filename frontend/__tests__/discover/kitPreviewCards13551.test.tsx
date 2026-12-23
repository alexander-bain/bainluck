/** @jest-environment jsdom */
// Kit v1 cards in Discover behind the owner's `?kit=1` (#13551), drawn through
// the real DiscoverCard. The cards are invented, and the server's own test
// (test_kit_discover_cards_13551) holds the same file: the answers stored in it
// are what the server gives, so today's card and the kit card are compared on
// the numbers both really print.

import { createHash } from "crypto";
import { readFileSync } from "fs";
import { join } from "path";
import type { FeedBundleData, FeedItem } from "@/lib/types";
import INVENTED from "../fixtures/kitDiscover13551.json";

type Answer = { fits: boolean; layout: string | null; kit_card: Record<string, unknown> | null };
type Card = { case: string; item: FeedItem; answer: Answer };
type Answers = Record<string, unknown>;
type Trial = {
  case: string;
  place: number;
  raw: number;
  percent: number;
  won: "shown" | "other" | null;
};

/** The server's test names the same one, so neither copy changes alone. */
const FINGERPRINT = "961a57a37d5e2e4c5748a25db3f12cc991e8a0dcb17d95e7e9da99491e5cbf08";
const SET = INVENTED as unknown as { now: string; cards: Card[]; trials: Trial[] };
const CARDS = SET.cards;
const idOf = (item: FeedItem) => String((item.data as { id: string }).id);
const copyOf = <T,>(value: T): T => JSON.parse(JSON.stringify(value));
const named = (name: string) => copyOf(CARDS.find((c) => c.case === name)!);
const stored = (cards: Card[]): Answers =>
  Object.fromEntries(cards.map((c) => [idOf(c.item), c.answer]));
/** The invented card with one row's chance, and maybe a result, changed as the feed would. */
function tried(trial: Trial): FeedItem {
  const { item } = named(trial.case);
  const data = item.data as Record<string, any>;
  const row = data.roundup.machinery_card.rows[trial.place];
  const outcomes: Record<string, any>[] = data.items.find(
    (m: { data: { id: number } }) => m.data.id === row.market_id,
  ).data.top_outcomes;
  const shown = outcomes.find((o) => o.id === row.outcome_id)!;
  for (const holder of [row, data.roundup.rows[trial.place], shown]) {
    Object.assign(holder, { probability: trial.raw, rendered_percent: trial.percent });
    delete holder.unfloored_percent;
  }
  if (trial.won === "shown") shown.is_winner = true;
  if (trial.won === "other") outcomes.find((o) => o !== shown)!.is_winner = true;
  return item;
}
/** What the page sends for a card. */
function bodyOf(item: FeedItem): string {
  const { sentCard } =
    require("@/lib/discover/kitPreview") as typeof import("@/lib/discover/kitPreview");
  return sentCard(item)!.body;
}
const FITTING = CARDS.filter((c) => c.answer.fits).map((c) => c.case);

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ children, ...rest }: { children: React.ReactNode }) => <a {...rest}>{children}</a>,
}));
jest.mock("next/navigation", () => ({ useRouter: () => ({ push: jest.fn() }) }));

// Each test opens one or two fresh pages, and a fresh page loads every card.
jest.setTimeout(60_000);

const SIGNED_IN = "bainluck_previouslySignedIn";
let close: (() => void) | null = null;

/** Opens a Discover page holding `items` in a fresh browser. */
async function open(
  items: FeedItem[],
  {
    search = "?kit=1",
    signedIn = true,
    owner = true,
    ask = async (): Promise<Answers> => stored(CARDS),
    withoutPreview = false,
  } = {},
) {
  jest.resetModules();
  window.history.replaceState({}, "", `/discover${search}`);
  window.localStorage.clear();
  if (signedIn) window.localStorage.setItem(SIGNED_IN, "true");
  const isOwner = jest.fn(async () => owner);
  const askForKitCards = jest.fn(ask);
  jest.doMock("@/lib/discover/kitPreviewOwner", () => ({ isOwner, askForKitCards }));
  jest.dontMock("@/components/discover/kit/KitPreviewSlot");
  if (withoutPreview) {
    // Today's page: the slot is not there at all.
    jest.doMock("@/components/discover/kit/KitPreviewSlot", () => ({
      KIT_WAITING_CLASS: "",
      useKitWaiting: () => false,
      KitPreviewSlot: ({ today }: { today: (open: boolean) => React.ReactNode }) => today(false),
    }));
  }
  const { act } = require("react") as typeof import("react");
  const { createRoot } = require("react-dom/client") as typeof import("react-dom/client");
  const { default: DiscoverCard } =
    require("@/components/DiscoverCard") as typeof import("@/components/DiscoverCard");
  const host = document.body.appendChild(document.createElement("main"));
  const root = createRoot(host);
  const draw = (next: FeedItem[]) =>
    act(async () => {
      root.render(
        next.map((item) => (
          <section key={idOf(item)} data-card={idOf(item)}>
            <DiscoverCard groupedItem={{ type: "single", item }} positionIndex={0} />
          </section>
        )),
      );
    });
  const pass = (ms: number) =>
    act(async () => {
      await jest.advanceTimersByTimeAsync(ms);
    });
  close = () => {
    act(() => root.unmount());
    host.remove();
  };
  await draw(items);
  const card = (item: FeedItem) => host.querySelector(`[data-card="${idOf(item)}"]`)!;
  const kit = (item: FeedItem) => card(item).querySelector('[data-testid="kit-preview-card"]');
  return { host, draw, pass, card, kit, isOwner, askForKitCards, act };
}

/** Today's markup of each card, by id. */
async function todayOf(items: FeedItem[]): Promise<Map<string, Element>> {
  const page = await open(items, { withoutPreview: true, search: "" });
  const cards = new Map(items.map((i) => [idOf(i), page.card(i).cloneNode(true) as Element]));
  shut();
  return cards;
}

function shut() {
  close?.();
  close = null;
}

/** The percents a card prints. Neighbouring blocks are read apart, the way they are drawn. */
function percents(el: Element | null): string[] {
  const copy = el?.cloneNode(true) as Element | undefined;
  copy?.querySelectorAll("div, p, h3, li, span").forEach((block) => block.append(" "));
  return copy?.textContent?.replace(/(\d) +%/g, "$1%").match(/\d+%/g) ?? [];
}

beforeAll(() => {
  process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1 = "true";
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  // jsdom has no screen: nothing ever scrolls into view.
  global.IntersectionObserver = class {
    observe() {}
    disconnect() {}
  } as unknown as typeof IntersectionObserver;
});
beforeEach(() => {
  jest.useFakeTimers({ now: new Date(SET.now) });
  global.fetch = jest.fn(() => Promise.reject(new Error("a test never reaches the network")));
});
afterEach(() => {
  shut();
  jest.useRealTimers();
});

const all = CARDS.map((c) => c.item);

it("the invented cards are the ones the server's test answers", () => {
  const file = readFileSync(join(__dirname, "../fixtures/kitDiscover13551.json"));
  expect(createHash("sha256").update(file).digest("hex")).toBe(FINGERPRINT);
});

describe("everybody but the owner", () => {
  it.each([
    ["the switch is off", { search: "" }],
    ["the owner turned it off", { search: "?kit=0" }],
    ["a reader without an account types ?kit=1", { signedIn: false }],
  ])("%s: today's page, byte for byte, and no request", async (_who, options) => {
    const today = await open(all, { withoutPreview: true, search: "" });
    const expected = today.host.innerHTML;
    shut();
    const page = await open(all, options);
    expect(page.host.innerHTML).toBe(expected);
    await page.pass(10_000);
    expect(page.host.innerHTML).toBe(expected);
    expect(page.isOwner).not.toHaveBeenCalled();
    expect(page.askForKitCards).not.toHaveBeenCalled();
    expect(global.fetch).not.toHaveBeenCalled();
  });

  it("a signed-in reader who is not the owner gets today's page after the check", async () => {
    const today = await open(all, { withoutPreview: true, search: "" });
    const expected = today.host.innerHTML;
    shut();
    const page = await open(all, { owner: false });
    await page.pass(100);
    expect(page.host.innerHTML).toBe(expected);
    expect(page.askForKitCards).not.toHaveBeenCalled();
  });
});

describe("the owner's page", () => {
  it("draws the kit look of every card that fits, and today's card for the rest", async () => {
    const today = await todayOf(all);
    const page = await open(all);
    await page.pass(100);
    expect(page.askForKitCards).toHaveBeenCalledTimes(1);
    for (const { item, answer } of CARDS) {
      expect(page.kit(item)?.getAttribute("data-kit-look") ?? null).toBe(answer.layout);
      if (!answer.fits) {
        const inside = page.card(item).querySelector("[data-card-form] > div")!.innerHTML;
        const before = today.get(idOf(item))!.querySelector("[data-card-form]")!.innerHTML;
        expect(inside).toBe(before);
      }
    }
  });

  it.each(FITTING)("%s: opens the same page, with the same like, share and not-for-me", async (name) => {
    const { item } = named(name);
    const today = (await todayOf([item])).get(idOf(item))!;
    const page = await open([item]);
    await page.pass(100);
    const kit = page.kit(item)!;
    const bar = '[data-testid="bundle-action-bar"]';
    expect(kit.querySelector(bar)!.outerHTML).toBe(today.querySelector(bar)!.outerHTML);

    const pageHref = (item.data as { collection_ref?: { href: string } }).collection_ref?.href;
    const links = Array.from(kit.querySelectorAll("a[href]")).map((a) => a.getAttribute("href"));
    expect(links).toEqual(pageHref ? [pageHref] : []);
    if (pageHref) expect(today.querySelector(`a[href="${pageHref}"]`)).not.toBeNull();
  });

  // Both cards print these; the raw prices would round to 57% and 100% on the award.
  it.each([
    ["stack", ["58%", "41%", "34%"]],
    ["countdown", ["62%", "39%", "15%", "8%"]],
    ["grid", ["58%", "99%", "34%", "94%", "6%", "98%"]],
    ["axis", ["35%", "41%", "33%"]],
  ])("%s: one outcome never shows two different chances", async (name, shared) => {
    const { item } = named(name as string);
    const today = percents((await todayOf([item])).get(idOf(item))!);
    const page = await open([item]);
    await page.pass(100);
    const drawn = percents(page.kit(item));
    expect(today).toEqual(expect.arrayContaining(shared as string[]));
    expect(drawn).toEqual(expect.arrayContaining(shared as string[]));
  });

  it("a set without a page keeps its button, which opens today's card with every member", async () => {
    const { item } = named("tiles");
    const page = await open([item]);
    await page.pass(100);
    const button = Array.from(page.kit(item)!.querySelectorAll("button")).find(
      (b) => b.textContent === "All 3 markets",
    )!;
    await page.act(async () => button.click());
    expect(page.kit(item)).toBeNull();
    const shown = page.card(item).textContent;
    for (const member of (item.data as unknown as { items: { data: { name: string } }[] }).items) {
      expect(shown).toContain(member.data.name.replace(/\?$/, ""));
    }
  });

  it("a member that settles turns the card back into today's at once", async () => {
    const { item } = named("axis");
    const page = await open([item]);
    await page.pass(100);
    expect(page.kit(item)).not.toBeNull();
    const settled = copyOf(item);
    (settled.data as unknown as { items: { data: { status: string } }[] }).items[0].data.status =
      "resolved";
    await page.draw([settled]);
    expect(page.kit(item)).toBeNull();
  });
});

describe("what the server judges by", () => {
  it("every raw chance and every result is sent as the page holds it", () => {
    for (const trial of SET.trials) {
      const held = tried(trial).data as Record<string, any>;
      const sent = JSON.parse(bodyOf(tried(trial))).data;
      const { machinery_card: card, rows } = sent.roundup;
      expect(card.rows).toEqual(held.roundup.machinery_card.rows);
      expect(card.rows[trial.place].probability).toBe(trial.raw);
      expect(rows).toEqual(held.roundup.rows);
      const outcomes = (data: Record<string, any>) =>
        data.items.map((m: Record<string, any>) => m.data.top_outcomes);
      expect(outcomes(sent)).toEqual(outcomes(held));
      const winners = outcomes(sent).flat().filter((o: { is_winner: boolean }) => o.is_winner);
      expect(winners).toHaveLength(trial.won ? 1 : 0);
    }
  });
});

describe("anything wrong means today's card", () => {
  const { item, answer } = named("stack");
  const broken = (change: (spec: Record<string, any>) => void): unknown => {
    const copy = copyOf(answer) as { kit_card: Record<string, any> };
    change(copy.kit_card);
    return copy;
  };
  const cases: [string, () => Promise<Answers>][] = [
    ["the card is missing from the reply", async () => ({})],
    ["the server says it does not fit", async () => ({ [idOf(item)]: { ...answer, fits: false } })],
    ["the layout is unknown", async () => ({ [idOf(item)]: broken((s) => (s.layout = "spiral")) })],
    ["a mark is unknown", async () => ({
      [idOf(item)]: broken((s) => (s.body.items[0].marks[0].mark = "hologram")),
    })],
    ["the version is unknown", async () => ({ [idOf(item)]: broken((s) => (s.kit_version = 2)) })],
    ["the card breaks while it is drawn", async () => ({
      [idOf(item)]: broken((s) => (s.body.items[0].marks[1].text = { not: "text" })),
    })],
    ["the server refuses", async () => Promise.reject(new Error("403"))],
    ["the server never answers", () => new Promise(() => {})],
  ];

  it.each(cases)("%s", async (_what, ask) => {
    const error = jest.spyOn(console, "error").mockImplementation(() => {});
    const today = (await todayOf([item])).get(idOf(item))!;
    const page = await open([item], { ask });
    await page.pass(5_000);
    expect(page.kit(item)).toBeNull();
    const inside = page.card(item).querySelector("[data-card-form] > div")!.innerHTML;
    expect(inside).toBe(today.querySelector("[data-card-form]")!.innerHTML);
    error.mockRestore();
  });
});

describe("a card that says more today than a kit card can", () => {
  type Roundup = { rows: { observed_at?: string }[] };

  it.each([
    ["one row's price is old", (r: Roundup) => (r.rows[1].observed_at = "2020-01-01T00:00:00Z")],
    ["every price is old", (r: Roundup) => r.rows.forEach((x) => (x.observed_at = "2020-01-01T00:00:00Z"))],
  ])("%s: today's card stays, because it prints the age", async (_what, age) => {
    const { item } = named("countdown");
    const page = await open([item]);
    await page.pass(100);
    expect(page.kit(item)).not.toBeNull();
    shut();
    age((item.data as unknown as { roundup: Roundup }).roundup);
    const old = await open([item]);
    await old.pass(100);
    expect(old.kit(item)).toBeNull();
    expect(old.card(item).textContent).toMatch(/\d+d ago/);
    expect(old.askForKitCards).not.toHaveBeenCalled();
  });

  it("a round-up without a page to open is not drawn today, and not in the kit either", async () => {
    const { item } = named("axis");
    delete (item.data as { collection_ref?: object }).collection_ref;
    const page = await open([item]);
    await page.pass(100);
    expect(page.card(item).textContent).toBe("");
  });
});

describe("why a card is in the reader's feed", () => {
  const MOVED_UP = {
    personalized: true,
    multiplier: 1.35,
    personalization_reasons: ["your_team:0.35"],
  };
  const MOVED_DOWN = {
    ...MOVED_UP,
    multiplier: 0.9,
    personalization_reasons: ["your_team:0.35", "sport_suppress:-0.50"],
  };
  const membersOf = (item: FeedItem) => (item.data as FeedBundleData).items;
  const nameOf = (member: FeedItem) => (member.data as { name: string }).name;
  const marksIn = (card: Element | null) =>
    Array.from(card?.querySelectorAll('[data-testid="for-you-cue"]') ?? []);

  /** An invented card with the members in these places moved in this reader's feed. */
  function moved(name: string, places: number[], how: object = MOVED_UP): FeedItem {
    const { item } = named(name);
    places.forEach((place) => Object.assign(membersOf(item)[place], how));
    return item;
  }

  async function bothLooks(item: FeedItem) {
    const today = (await todayOf([item])).get(idOf(item))!;
    const page = await open([item]);
    await page.pass(100);
    const kit = page.kit(item)!;
    expect(kit).not.toBeNull();
    return { today, kit };
  }

  it("the mark is on the same member as today, with the same words", async () => {
    for (const place of [0, 1, 2]) {
      const item = moved("tiles", [place]);
      const name = nameOf(membersOf(item)[place]);
      const { today, kit } = await bothLooks(item);
      const [before, ...others] = marksIn(today);
      expect(others).toEqual([]);
      expect(before.closest("a")!.querySelector('[data-testid="compact-row-title"]')!.textContent).toBe(name);
      expect(marksIn(kit).map((mark) => mark.outerHTML)).toEqual([before.outerHTML]);
      expect(marksIn(kit)[0].parentElement!.textContent).toBe(`Your team ${name}`);
      expect(kit.querySelector("[aria-label]")!.getAttribute("aria-label")).toContain(
        `In your feed because: one of your teams (${name}).`,
      );
      shut();
    }
  });

  it("a mark on every row is printed once, for the whole card", async () => {
    const { today, kit } = await bothLooks(moved("tiles", [0, 1, 2]));
    expect(marksIn(today)).toHaveLength(3);
    expect(marksIn(kit)).toHaveLength(1);
    expect(marksIn(kit)[0].parentElement!.textContent!.trim()).toBe("Your team");
  });

  it("no mark where today's card has none", async () => {
    // A member today's card shows only after "All N markets".
    const long = named("tiles").item;
    const extra = [1, 2, 3].map((n) => {
      const member = copyOf(membersOf(long)[0]);
      Object.assign(member.data, { id: 90_000 + n, name: `Spare market ${n}` });
      return member;
    });
    Object.assign(extra[2], MOVED_UP);
    membersOf(long).push(...extra);
    for (const item of [long, moved("tiles", [0, 1, 2], MOVED_DOWN), named("tiles").item]) {
      const { today, kit } = await bothLooks(item);
      expect(marksIn(today)).toEqual([]);
      expect(marksIn(kit)).toEqual([]);
      expect(kit.innerHTML).not.toContain("In your feed because");
      shut();
    }
  });

  it.each(FITTING)("%s: marked when today's card is, and only then", async (name) => {
    const everyone = membersOf(named(name).item).map((_, place) => place);
    const { today, kit } = await bothLooks(moved(name, everyone));
    expect(marksIn(kit).length > 0).toBe(marksIn(today).length > 0);
  });

  it("the reader's own reasons are never sent", () => {
    const body = bodyOf(moved("tiles", [0, 1]));
    expect(body).toBe(bodyOf(named("tiles").item));
    expect(body).not.toContain("personaliz");
  });
});

describe("a page that stays still", () => {
  it("every first card waits unseen, then all are drawn at once", async () => {
    let reply: (answers: Answers) => void = () => {};
    const page = await open(all, { ask: () => new Promise((ok) => (reply = ok)) });
    const waits = () =>
      all.map((i) => page.card(i).firstElementChild!.className.includes("animate-pulse"));
    expect(waits()).toEqual(all.map(() => true));
    await page.pass(1_000);
    expect(waits()).toEqual(all.map(() => true));
    reply(stored(CARDS));
    await page.pass(0);
    expect(waits()).toEqual(all.map(() => false));
    expect(page.host.querySelectorAll('[data-testid="kit-preview-card"]')).toHaveLength(FITTING.length);
  });
});

describe("a screen reader gets the same facts", () => {
  const spoken = async (name: string, change?: (card: Card) => void) => {
    const card = named(name);
    change?.(card);
    const page = await open([card.item], { ask: async () => stored([card]) });
    await page.pass(100);
    return page.kit(card.item)!.querySelector("[aria-label]")!.getAttribute("aria-label")!;
  };

  it.each([
    ["stack", ["The Keeper · Tobin Ashgrove 58%", "Theme song · Wren Calloway 34%"]],
    ["slate", ["Old Mill Foxes 49%, Harbor City Gulls 51%"]],
    ["countdown", ["all of these end on March 31", "Will the Lindow tram open? 39%"]],
    ["grid", ["The Paper Harbor: Wins 58%, Nominated 99%"]],
    ["tiles", ["Harbor Line runs its new trains: before Jul 1 '20 21%, before Jan 1 '21 57%"]],
    ["axis", ["Port Lindow, 10°C, 35%"]],
    ["bubble", ["Northern Playoffs? Harbor City Gulls lead at 97%", "Copper Hill Rams: 66%", "75% or more (4): Gulls, Foxes, Bears, Seals"]],
  ])("%s", async (name, facts) => {
    const label = await spoken(name as string);
    for (const fact of facts as string[]) expect(label).toContain(fact);
  });

  it("says under 1% and over 99%", async () => {
    const label = await spoken("stack", (card) => {
      const rows = (card.answer.kit_card as any).body.items;
      rows[0].marks.at(-1).display = ">99%";
      rows[1].marks.at(-1).display = "<1%";
    });
    expect(label).toContain("Tobin Ashgrove over 99%");
    expect(label).toContain("Odette Marlow under 1%");
  });
});

describe("one scale under all bars", () => {
  it("the bars and the scale leave the same room for the numbers; other pages keep their markup", async () => {
    const { item, answer } = named("axis");
    const page = await open([item]);
    await page.pass(100);
    const kit = page.kit(item)!;
    const rooms = Array.from(kit.querySelectorAll('[class*="w-[100px]"]'));
    expect(rooms.map((r) => r.textContent)).toEqual(["10°C35%", "16°C41%", "24°C33%"]);
    // 100 px of room and the 8 px gap beside it.
    expect(kit.querySelector('[class*="mr-[108px]"]')!.textContent).toBe("5°C11°C17°C23°C29°C");

    const { createRoot } = require("react-dom/client");
    const { KitCardRenderer } = require("@/components/discover/kit/KitCardRenderer");
    const elsewhere = document.createElement("div");
    await page.act(async () => createRoot(elsewhere).render(<KitCardRenderer spec={answer.kit_card} />));
    expect(elsewhere.textContent).toContain("24°C33%");
    expect(elsewhere.innerHTML).not.toMatch(/w-\[100px\]|mr-\[108px\]/);
  });
});

describe("what the server cannot vouch for", () => {
  it("a source count nobody knows is not printed", async () => {
    const card = named("stack");
    const page = await open([card.item]);
    await page.pass(100);
    expect(page.kit(card.item)!.textContent).toContain("1 source");
    shut();
    const unknown = { ...card.answer, source_count_known: false };
    const next = await open([card.item], { ask: async () => ({ [idOf(card.item)]: unknown }) });
    await next.pass(100);
    expect(next.kit(card.item)!.textContent).not.toContain("source");
  });

  it("a calendar is drawn when one comes, though no Discover set makes one today", async () => {
    const { item, answer } = named("stack");
    const day = (name: string, chance: string) => ({
      date_key: name,
      marks: [
        { mark: "word", text: name, style: "meta" },
        { mark: "tile", shade: 0.2, center_label: chance },
      ],
    });
    const calendar = {
      ...answer.kit_card,
      layout: "calendar",
      variant: null,
      body: { days: [day("Mar 3", "12%"), day("Mar 4", "20%")] },
    };
    const page = await open([item], {
      ask: async () => ({ [idOf(item)]: { ...answer, layout: "calendar", kit_card: calendar } }),
    });
    await page.pass(100);
    const kit = page.kit(item)!;
    expect(kit.getAttribute("data-kit-look")).toBe("calendar");
    expect(kit.querySelector("[aria-label]")!.getAttribute("aria-label")).toContain("Mar 3 12%. Mar 4 20%");
  });
});
