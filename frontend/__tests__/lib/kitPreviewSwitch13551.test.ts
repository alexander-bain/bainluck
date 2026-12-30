// The owner's switch for kit cards in Discover (#13551): who is asked, what is
// remembered, and which numbers a kit card may be drawn for.

import {
  KIT_ANSWER_MS,
  KIT_CARDS_PER_REQUEST,
  KIT_KEEP_MS,
  KIT_PREVIEW_STORAGE_SLOT,
  KIT_WAIT_MS,
  SIGN_IN_MARKS,
  TAKEN_BACK,
  createKitPreview,
  sentCard,
  type KitPreviewWorld,
} from "@/lib/discover/kitPreview";
import { RETRACTED_RESOLUTION_SOURCE } from "@/components/futures/OutcomeRow";
import type { KitV1CardSpec } from "@/components/discover/kit/types";
import type { FeedItem } from "@/lib/types";

type Reply = Record<string, unknown>;

const onScreen = () => false;
const belowTheScreen = () => true;

function market(id: number, percent: number, more: object = {}): FeedItem {
  const top = { id: id * 10, name: "Yes", probability: percent / 100, rendered_percent: percent };
  const data = { id, name: `Market ${id}`, status: "open", top_outcomes: [top], ...more };
  return { type: "futures", data } as unknown as FeedItem;
}

function grouped(id: string, members: FeedItem[], more: object = {}): FeedItem {
  const data = { id, title: id, kind: "theme", items: members, ...more };
  return { type: "bundle", headline: id, data } as unknown as FeedItem;
}

/** Answers every card with a spec whose headline is the numbers it was sent. */
function answerAll(body: string): Reply {
  const cards = JSON.parse(body).cards as { key: string; item: FeedItem }[];
  return Object.fromEntries(
    cards.map(({ key, item }) => {
      const members = (item.data as unknown as { items: { data: Reply }[] }).items;
      const numbers = members.map(
        (m) => (m.data.top_outcomes as { rendered_percent: number }[])?.[0].rendered_percent,
      );
      return [key, { common_headline: numbers.join(",") }];
    }),
  );
}

function openPage({
  search = "?kit=1",
  pathname = "/discover",
  signedIn = true,
  owner = async () => true,
  ask = async (body: string) => answerAll(body),
  slot = null as string | null,
} = {}) {
  const slots = new Map<string, string>(slot ? [[KIT_PREVIEW_STORAGE_SLOT, slot]] : []);
  const page = { pathname, search };
  const world = {
    page: () => page,
    storage: () => ({
      getItem: (key: string) => slots.get(key) ?? null,
      setItem: (key: string, value: string) => void slots.set(key, value),
    }),
    signedIn: () => signedIn,
    isOwner: jest.fn(owner),
    ask: jest.fn(ask),
    drawing: jest.fn(async () => ({
      KitPreviewCard: () => null,
      readKitAnswer: (answer: unknown) => (answer as KitV1CardSpec) ?? null,
    })),
  } satisfies KitPreviewWorld;
  const kit = createKitPreview(world);
  const redraw = jest.fn();
  kit.subscribe(redraw);
  return { kit, world, slots, page, redraw };
}

const pass = (ms: number) => jest.advanceTimersByTimeAsync(ms);
const silent = ({ world }: ReturnType<typeof openPage>) => {
  expect(world.isOwner).not.toHaveBeenCalled();
  expect(world.ask).not.toHaveBeenCalled();
  expect(world.drawing).not.toHaveBeenCalled();
};

beforeEach(() => jest.useFakeTimers());
afterEach(() => jest.useRealTimers());

describe("who is asked", () => {
  it.each(["", "?kit=", "?kit=2", "?kit=yes", "?Kit=1", "?moves=1"])(
    "%p is not a request: nobody is asked and nothing waits",
    async (search) => {
      const page = openPage({ search });
      expect([page.kit.isOn(), page.kit.isWaiting()]).toEqual([false, false]);
      await pass(10_000);
      silent(page);
      expect(page.slots.size).toBe(0);
      expect(page.redraw).not.toHaveBeenCalled();
    },
  );

  it("a reader without an account who types ?kit=1 gets today's page, with no request", async () => {
    const page = openPage({ signedIn: false });
    expect(page.kit.isWaiting()).toBe(false);
    await pass(10_000);
    silent(page);
    expect(page.slots.size).toBe(0);
  });

  it.each([
    ["says no", async () => false],
    ["fails", async () => Promise.reject(new Error("no connection"))],
  ])("a signed-in reader whose owner check %s gets today's page", async (_how, owner) => {
    const page = openPage({ owner });
    await pass(10);
    expect([page.kit.isOn(), page.kit.isWaiting()]).toEqual([false, false]);
    expect(page.world.isOwner).toHaveBeenCalledTimes(1);
    expect(page.world.ask).not.toHaveBeenCalled();
    expect(page.world.drawing).not.toHaveBeenCalled();
    expect(page.slots.size).toBe(0);
  });

  it("?kit=1 is remembered for the owner, and ?kit=0 turns it off without a request", async () => {
    const first = openPage();
    await pass(10);
    expect(first.kit.isOn()).toBe(true);
    expect(first.slots.get(KIT_PREVIEW_STORAGE_SLOT)).toBe("1");

    const next = openPage({ search: "", slot: "1" });
    await pass(10);
    expect(next.kit.isOn()).toBe(true);

    const off = openPage({ search: "?kit=0", slot: "1" });
    await pass(10_000);
    expect(off.kit.isOn()).toBe(false);
    expect(off.slots.get(KIT_PREVIEW_STORAGE_SLOT)).toBe("0");
    silent(off);

    const after = openPage({ search: "", slot: "0" });
    await pass(10_000);
    expect(after.kit.isOn()).toBe(false);
    silent(after);
  });

  it("the grading pages draw the same cards and never change them", async () => {
    const page = openPage({ pathname: "/grade", slot: "1" });
    expect([page.kit.isOn(), page.kit.isWaiting()]).toEqual([false, false]);
    await pass(10_000);
    silent(page);
  });

  it("leaving Discover turns the preview off at once, and coming back turns it on", async () => {
    const { kit, page } = openPage();
    await pass(10);
    page.pathname = "/grade/pair";
    expect(kit.isOn()).toBe(false);
    page.pathname = "/";
    expect(kit.isOn()).toBe(true);
  });

  it("the sign-in marks are the ones the sign-in code writes", () => {
    const { SIGNED_IN_MARKER } = jest.requireActual("@/hooks/useAuth");
    const { BACKEND_AUTH_KEY } = jest.requireActual("@/lib/firebase");
    expect(SIGN_IN_MARKS).toEqual([SIGNED_IN_MARKER, BACKEND_AUTH_KEY]);
  });
});

describe("which card is drawn", () => {
  const three = (percent: number) => [market(1, percent), market(2, 30), market(3, 20)];
  const headline = (kit: ReturnType<typeof createKitPreview>, item: FeedItem) =>
    kit.lookFor(sentCard(item))?.common_headline ?? "today";

  it("one request carries the cards of one page, and each answer meets its own card", async () => {
    const { kit, world } = openPage();
    await pass(10);
    const cards = [grouped("a", three(10)), grouped("b", three(40))];
    cards.forEach((card) => kit.want(sentCard(card), onScreen));
    await pass(50);
    expect(world.ask).toHaveBeenCalledTimes(1);
    expect(cards.map((card) => headline(kit, card))).toEqual(["10,30,20", "40,30,20"]);
  });

  it("a long page is sent in parts the server accepts", async () => {
    const { kit, world } = openPage();
    await pass(10);
    for (let n = 0; n < KIT_CARDS_PER_REQUEST + 3; n++) {
      kit.want(sentCard(grouped(`card ${n}`, three(n))), onScreen);
    }
    await pass(100);
    const sizes = world.ask.mock.calls.map(([body]) => JSON.parse(body).cards.length);
    expect(sizes).toEqual([KIT_CARDS_PER_REQUEST, 3]);
  });

  it("a moved price keeps the card for a moment, then draws the new number", async () => {
    const { kit } = openPage();
    await pass(10);
    kit.want(sentCard(grouped("a", three(10))), onScreen);
    await pass(50);
    const moved = grouped("a", three(11));
    kit.want(sentCard(moved), onScreen);
    expect(headline(kit, moved)).toBe("10,30,20");
    await pass(50);
    expect(headline(kit, moved)).toBe("11,30,20");
  });

  it("a moved price without a new answer goes back to today's card, and stays there", async () => {
    let asked = 0;
    const { kit } = openPage({
      ask: (body) => (++asked === 1 ? Promise.resolve(answerAll(body)) : new Promise(() => {})),
    });
    await pass(10);
    kit.want(sentCard(grouped("a", three(10))), onScreen);
    await pass(50);
    const moved = grouped("a", three(11));
    kit.want(sentCard(moved), onScreen);
    await pass(KIT_KEEP_MS - 1);
    expect(headline(kit, moved)).toBe("10,30,20");
    await pass(1);
    expect(headline(kit, moved)).toBe("today");
    await pass(KIT_ANSWER_MS);
    expect(headline(kit, moved)).toBe("today");
  });

  it("a slow answer to an older price never replaces a newer one", async () => {
    let asked = 0;
    const { kit } = openPage({
      ask: (body) =>
        new Promise((ok) => setTimeout(() => ok(answerAll(body)), ++asked === 2 ? 900 : 100)),
    });
    await pass(10);
    kit.want(sentCard(grouped("a", three(10))), onScreen);
    await pass(200);
    kit.want(sentCard(grouped("a", three(11))), onScreen);
    await pass(100);
    const newest = grouped("a", three(12));
    kit.want(sentCard(newest), onScreen);
    await pass(200);
    expect(headline(kit, newest)).toBe("12,30,20");
    await pass(2_000);
    expect(headline(kit, newest)).toBe("12,30,20");
  });

  it.each([
    ["settles", [market(1, 10, { status: "resolved" }), market(2, 30), market(3, 20)]],
    ["has a winner", [market(1, 10, { settled_winner: "Yes" }), market(2, 30), market(3, 20)]],
    ["leaves", [market(2, 30), market(3, 20)]],
    ["joins", [...three(10), market(4, 5)]],
  ])("a member that %s ends the kit card at once", async (_what, members) => {
    const { kit } = openPage();
    await pass(10);
    kit.want(sentCard(grouped("a", three(10))), onScreen);
    await pass(50);
    expect(headline(kit, grouped("a", three(10)))).toBe("10,30,20");
    expect(headline(kit, grouped("a", members))).toBe("today");
  });

  describe("an answer that has its result", () => {
    const DATES = ["By March", "By April", "By May"];
    /** Three markets with three dates each; `change` is laid over one of the nine. */
    const calendar = (at?: number, change: object = {}) =>
      grouped(
        "a",
        [0, 1, 2].map((m) =>
          market(m + 1, 0, {
            top_outcomes: DATES.map((name, d) => ({
              id: 100 * m + d,
              name,
              probability: [0.06, 0.08, 0.18][d],
              rendered_percent: [6, 8, 18][d],
              ...(at === 3 * m + d ? change : {}),
            })),
          }),
        ),
      );
    const NINE = [0, 1, 2, 3, 4, 5, 6, 7, 8];
    const lost = { is_winner: false, resolution_source: "api_settlement" };

    /** The kit card is drawn for the open calendar; what is left of it for the next one? */
    async function afterRefresh(next: FeedItem) {
      let asked = 0;
      const { kit } = openPage({
        ask: (body) =>
          ++asked === 1
            ? Promise.resolve(answerAll(body))
            : new Promise((ok) => setTimeout(() => ok({}), 3_100)),
      });
      await pass(10);
      kit.want(sentCard(calendar()), onScreen);
      await pass(50);
      expect(headline(kit, calendar())).toBe("6,6,6");
      kit.want(sentCard(next), onScreen);
      const seen = [headline(kit, next)];
      for (const wait of [2_250, 450, 1_000]) {
        await pass(wait);
        seen.push(headline(kit, next));
      }
      return seen;
    }

    it.each([
      ["lost at zero", { ...lost, probability: 0, rendered_percent: 0 }],
      ["lost and kept its last price", lost],
      ["won", { is_winner: true }],
      ["stands at exactly zero, with nobody saying why", { probability: 0 }],
    ])("a date that %s ends the kit card at once, wherever it stands", async (_what, change) => {
      for (const at of NINE) {
        expect(await afterRefresh(calendar(at, change))).toEqual(Array(4).fill("today"));
      }
    });

    it.each([
      ["moves in price", { probability: 0.07, rendered_percent: 7 }],
      ["had its grade taken back", { is_winner: null, resolution_source: TAKEN_BACK }],
      ["is only marked as not won", { is_winner: false }],
    ])("a date that %s keeps the kit card until its answer is due", async (_what, change) => {
      const kept = [expect.stringContaining(","), expect.stringContaining(","), "today", "today"];
      for (const at of NINE) expect(await afterRefresh(calendar(at, change))).toEqual(kept);
    });

    it("one date settling while another is taken back is not the same card", () => {
      const cast = (at: number) => sentCard(calendar(at, lost))!.cast;
      expect(new Set(NINE.map(cast)).size).toBe(9);
    });

    it("knows a grade that was taken back by the name the market page uses", () => {
      expect(TAKEN_BACK).toBe(RETRACTED_RESOLUTION_SOURCE);
    });
  });

  it.each([
    ["refuses", () => Promise.reject(new Error("403"))],
    ["never answers", () => new Promise<Reply>(() => {})],
    ["answers without this card", async () => ({})],
    ["answers with nothing", async () => null as unknown as Reply],
  ])("today's card stays when the server %s", async (_how, ask) => {
    const { kit } = openPage({ ask });
    await pass(10);
    const card = grouped("a", three(10));
    kit.want(sentCard(card), onScreen);
    await pass(KIT_ANSWER_MS + 100);
    expect([headline(kit, card), kit.isWaiting()]).toEqual(["today", false]);
  });
});

describe("a page that stays still", () => {
  const card = grouped("a", [market(1, 10), market(2, 30), market(3, 20)]);
  const later = grouped("b", [market(4, 10), market(5, 30), market(6, 20)]);
  const drawn = (kit: ReturnType<typeof createKitPreview>, item: FeedItem) =>
    kit.lookFor(sentCard(item)) !== null;

  it("the first cards wait for their answer and are drawn once", async () => {
    const { kit } = openPage();
    expect(kit.isWaiting()).toBe(true);
    await pass(10);
    kit.want(sentCard(card), onScreen);
    expect(kit.isWaiting()).toBe(true);
    await pass(50);
    expect([kit.isWaiting(), drawn(kit, card)]).toEqual([false, true]);
  });

  it("nobody waits for more than three seconds, and a late answer changes nothing on the screen", async () => {
    const { kit } = openPage({
      ask: (body) => new Promise((ok) => setTimeout(() => ok(answerAll(body)), KIT_WAIT_MS + 200)),
    });
    await pass(10);
    kit.want(sentCard(card), onScreen);
    kit.want(sentCard(later), belowTheScreen);
    await pass(KIT_WAIT_MS - 10);
    expect(kit.isWaiting()).toBe(false);
    await pass(1_000);
    expect([drawn(kit, card), drawn(kit, later)]).toEqual([false, true]);
  });

  it("the page swaps its saved cards for fresh ones: the wait lasts until those are answered", async () => {
    const { kit } = openPage({
      ask: (body) => new Promise((ok) => setTimeout(() => ok(answerAll(body)), 300)),
    });
    await pass(10);
    kit.want(sentCard(card), onScreen);
    await pass(100);
    const fresh = grouped("a", [market(1, 12), market(2, 30), market(3, 20)]);
    kit.want(sentCard(fresh), onScreen);
    await pass(250);
    // The saved card's answer is in; it is not the answer to the card on the page.
    expect([kit.isWaiting(), drawn(kit, fresh)]).toEqual([true, false]);
    await pass(100);
    expect([kit.isWaiting(), drawn(kit, fresh)]).toEqual([false, true]);
    expect(kit.lookFor(sentCard(fresh))?.common_headline).toBe("12,30,20");
  });

  it("a page without grouped cards does not wait for an answer", async () => {
    const { kit, world } = openPage();
    await pass(100);
    expect(kit.isWaiting()).toBe(false);
    expect(world.ask).not.toHaveBeenCalled();
  });

  it("a card met later changes only while it is below the screen", async () => {
    const { kit } = openPage();
    await pass(10);
    kit.want(sentCard(card), onScreen);
    await pass(50);
    const seen = grouped("c", [market(7, 10), market(8, 30), market(9, 20)]);
    kit.want(sentCard(later), belowTheScreen);
    kit.want(sentCard(seen), onScreen);
    await pass(50);
    expect([drawn(kit, later), drawn(kit, seen)]).toEqual([true, false]);
  });
});

describe("what is sent", () => {
  const game = (id: number, chance: number, more: object = {}): FeedItem => {
    const mark = { state: "blend", sources: [{ key: "one", probability: chance }] };
    const data = { id, home_team: "Gulls", status: "live", hero_probability: chance };
    return { type: "event", data: { ...data, source_mark: mark, ...more } } as unknown as FeedItem;
  };
  const night = (games: FeedItem[]) =>
    grouped("night", games, { kind: "roundup", roundup: { rows: [{ event_id: 1, rendered_percent: 51 }] } });

  it("a live game's ticking price asks for nothing: its row prints the number", () => {
    const now = sentCard(night([game(1, 0.51), game(2, 0.4)]))!;
    const then = sentCard(night([game(1, 0.58, { home_score: 3 }), game(2, 0.9)]))!;
    expect(then).toEqual(now);
    // The second game is on no row, so today's card does not show it and it is not sent.
    expect(JSON.parse(now.body).data.items.map((m: { data: Reply }) => m.data.id)).toEqual([1]);
    expect(JSON.parse(now.body).data.items[0].data.source_mark).toEqual({ sources: [{ key: "one" }] });
  });

  it("a clock that ticks on a member is not a change of the card", () => {
    const at = (updated_at: string) =>
      sentCard(grouped("a", [market(1, 10, { updated_at }), market(2, 30)]));
    expect(at("2020-03-02T18:00:00Z")).toEqual(at("2020-03-02T18:05:00Z"));
  });

  it("a card that cannot be read is not sent", () => {
    expect(sentCard({ type: "bundle", data: { id: "a" } } as unknown as FeedItem)).toBeNull();
    expect(sentCard({ type: "bundle", data: null } as unknown as FeedItem)).toBeNull();
  });
});
