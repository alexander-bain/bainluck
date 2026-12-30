/**
 * @jest-environment jsdom
 *
 * #14071: Share and Copy say the number the card shows.
 *
 * Every card of `contracts/one_number_surfaces.json` that has a Share button is drawn
 * closed and open. Each button is pressed twice: where the browser has a share sheet, and
 * where it can only copy. `shares` holds the sentences, a group's own last.
 */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(""),
  useRouter: () => ({ replace: () => {}, push: () => {} }),
}));
jest.mock("@/components/Analytics", () => ({
  useAnalyticsContext: () => ({ track: () => {} }),
}));

import { FuturesCard } from "@/components/discover/FuturesCard";
import { RoundupCard } from "@/components/discover/roundup/RoundupCard";
import { ThemeBundleCard } from "@/components/discover/ThemeBundleCard";
import type { CollectionHub } from "@/lib/collections";
import { buildCollectionShareDescription } from "@/lib/collectionShareCopy";
import type { FeedBundleData, FeedFuturesData, FeedItem } from "@/lib/types";
import CONTRACT from "../../contracts/one_number_surfaces.json";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const nothing = { liked: false, setLiked: () => {}, trending: false };

function market(data: unknown): React.ReactElement {
  return <FuturesCard item={{ type: "futures", data } as FeedItem} data={data as FeedFuturesData} {...nothing} />;
}

function card(item: FeedItem, open: boolean): React.ReactElement {
  if (item.type === "futures") return market(item.data);
  const { title, items, story_key } = item.data as FeedBundleData;
  return <ThemeBundleCard items={items} title={title} storyKey={story_key} startOpen={open} />;
}

/** What is on the card, and what each of its Share buttons says on both paths. */
async function press(drawn: React.ReactElement) {
  const page = document.createElement("div");
  const root = createRoot(page);
  await act(async () => root.render(drawn));
  const text = page.textContent ?? "";
  const sheet: string[] = [];
  const copied: string[] = [];
  const browser = (share: unknown) =>
    Object.defineProperties(navigator, {
      share: { configurable: true, value: share },
      clipboard: {
        configurable: true,
        value: { writeText: async (said: string) => void copied.push(said.split("\n")[0]) },
      },
    });
  for (const button of page.querySelectorAll<HTMLElement>('button[aria-label="Share this card"]')) {
    browser(async (said: ShareData) => void sheet.push(said.text ?? ""));
    await act(async () => button.click());
    browser(undefined);
    await act(async () => button.click());
  }
  await act(async () => root.unmount());
  return { text, sheet, copied };
}

beforeAll(() => {
  jest.useFakeTimers({ now: new Date("2097-03-01T10:01:00Z") });
});
afterAll(() => {
  jest.useRealTimers();
});

const SHARED = CONTRACT.cards.filter((c) => "shares" in c) as Array<
  (typeof CONTRACT.cards)[number] & { shares: string[] }
>;

describe.each([["closed", false], ["open", true]] as const)("a card that is %s", (_state, open) => {
  test.each(SHARED.map((c) => [c.name, c] as const))("shares its own number: %s", async (_name, c) => {
    const { sheet, copied } = await press(card(c.item as unknown as FeedItem, open));
    const said = open ? c.shares : c.shares.slice(-1);
    expect({ sheet, copied }).toEqual({ sheet: said, copied: said });
  });
});

test("the sentences quote what the cards print", () => {
  let quoted = 0;
  for (const c of SHARED) {
    const prints = c.prints as unknown as Record<string, string>;
    for (const said of c.shares.filter((sentence) => sentence.includes("%"))) {
      const named = Object.keys(prints).find((answer) => said.includes(`${answer}, `)) ?? "Yes";
      expect([said, said.endsWith(`${prints[named]} chance.`)]).toEqual([said, true]);
      quoted += 1;
    }
  }
  expect(quoted).toBe(14);
});

test("a board's leader is shared at the percent its row prints, not the one it was served", async () => {
  const chances = { "Avery Stone": 0.505, "Blake Rivers": 0.255, "Casey Moor": 0.155, "Dana Hill": 0.085 };
  const answers = Object.entries(chances);
  const { text, sheet, copied } = await press(
    market({
      id: 9001,
      name: "Who wins the Ashfern Bowl?",
      top_outcomes: answers.slice(0, 3).map(([name, probability], i) => ({
        id: i + 1, name, probability, rendered_percent: [50, 25, 15][i],
      })),
      outcome_count: 4,
      discover_card: {
        suggested_format: "outcome_distribution",
        field_is_a_race: true,
        remaining_outcome_count: 0,
        distribution_outcomes: answers.map(([label, probability]) => ({ label, probability })),
      },
    }),
  );
  expect(text).toContain("51%");
  expect(text).not.toContain("50%");
  const said = ["Who wins the Ashfern Bowl? Avery Stone, 51% chance."];
  expect({ sheet, copied }).toEqual({ sheet: said, copied: said });
});

describe("a board of dates", () => {
  const c = SHARED.find(({ name }) => name.startsWith("a board of dates"))!;
  type Row = { label: string };
  const data = c.item.data as unknown as { discover_card: { distribution_outcomes: Row[] } };
  const drawn = (row: (row: Row) => object, order?: string) =>
    press(
      market({
        ...data,
        discover_card: {
          ...data.discover_card,
          distribution_order: order,
          distribution_outcomes: data.discover_card.distribution_outcomes.map((one) => ({ ...one, ...row(one) })),
        },
      }),
    );

  test("in date order still shares its leader's row, which is not the first", async () => {
    const day = ({ label }: Row) => ({ date: new Date(`${label} UTC`).toISOString().slice(0, 10) });
    const { text, sheet } = await drawn(day, "chronological");
    expect(text.indexOf("June 30")).toBeGreaterThan(text.indexOf("May 19"));
    expect(sheet).toEqual(c.shares);
  });

  test("shares the percent its row shows when the row words the answer another way", async () => {
    const { text, sheet } = await drawn(({ label }) => ({ label: label.replace("June", "Jun") }));
    expect(text).toMatch(/Jun 30, 2097\s*85%/);
    expect(sheet).toEqual(c.shares);
  });
});

test("with no served percent, Share rounds as the card does", async () => {
  const { text, sheet } = await press(
    market({
      id: 9002,
      name: "Will the Ashfern line open in 2097?",
      top_outcomes: [{ id: 1, name: "Yes", probability: 0.795 }, { id: 2, name: "No", probability: 0.21 }],
      outcome_count: 2,
      discover_card: { suggested_format: "binary_probability" },
    }),
  );
  const shown = text.match(/\d+(?=%)/)?.[0];
  expect(sheet).toEqual([`Will the Ashfern line open in 2097? ${shown}% chance.`]);
});

test("a round-up shares the percent of the row it names", async () => {
  const { roundup } = CONTRACT.cards.find((c) => c.name.startsWith("a round-up: a long shot"))!.item.data as unknown as FeedBundleData;
  const rows = (roundup as unknown as { rows: Array<{ market_id: number; label: string; probability: number; rendered_percent: number }> }).rows.slice(1);
  const items = rows.map(({ market_id: id, label, probability, rendered_percent }) => ({
    type: "futures",
    data: { id, name: label, short_label: label, top_outcomes: [{ id, name: "Yes", probability, rendered_percent }] },
  })) as unknown as FeedItem[];
  const name = "Will it happen by May 31?";
  const { text, sheet, copied } = await press(
    <RoundupCard
      bundleId="roundup:by-may-31"
      title={name}
      contract={roundup}
      collectionRef={{ slug: "by-may-31", name, revision: 1, collection_count: 3 } as never}
      items={items}
    />,
  );
  expect(text).toContain("79%");
  const said = [`${name} Ashfern bridge opens, 79% chance.`];
  expect({ sheet, copied }).toEqual({ sheet: said, copied: said });
});

test("the link text of a collection quotes the percent on its page", () => {
  const { item } = CONTRACT.cards[0];
  const hub = {
    state: "published", title: "Ashfern", sections: [], note: null, subtitle: null,
    members: [{ type: "market", key: "market:2104", id: "2104", item }],
  } as unknown as CollectionHub;
  const said = buildCollectionShareDescription(hub, { unavailableFallback: "", gameDefaultSuffix: "" });
  expect(said).toBe("Ashfern. Yes 79% for Will the Ashfern bridge open in 2097? 1 market, each one clear percentage.");
});
