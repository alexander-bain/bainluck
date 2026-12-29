/** @jest-environment jsdom */
/**
 * #16896 — DURING A LIVE PRICE PREVIEW, SHARE AND COPY SAY THE NUMBER ON THE ROW.
 *
 * A Discover board of four independent choices read 64% for its first choice. A live
 * price preview moved that choice to 67% for ten seconds. The board went on reading
 * 64% (it draws `discover_card.distribution_outcomes`, which a preview does not touch),
 * and both Share and Copy sent "… 67%" (they read `top_outcomes`, which it does). When
 * the preview ran out all three read 64% again.
 *
 * The Checker's offline example, as written on #14071: an invented open, unscaled
 * market, four choices at 64, 56, 48 and 34, a same-source `market_preview` for the
 * first choice received at 1,000 ms with a 10,000 ms life, through `parseMarketPreview`,
 * `applyMarketPreview` and `overlayMarketPreviews`, then the card's Share button with
 * and without the system share sheet. Everything here is made up.
 *
 * EVERY CASE READS THREE THINGS OFF ONE RENDERED CARD: the number on the row the
 * message names, the message Share sends and the message Copy sends.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import type { FeedFuturesData, FeedItem } from "@/lib/types";
import type { DiscoverGroupedItem } from "@/components/discover/types";
import {
  applyMarketPreview,
  overlayMarketPreviews,
  parseMarketPreview,
  type MarketPreviews,
} from "@/lib/discover/marketPreview";
import { futuresDistributionBoard } from "@/lib/discover/futuresBoard";

jest.mock("next/navigation", () => ({
  __esModule: true,
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), prefetch: jest.fn() }),
}));
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));
jest.mock("next/image", () => ({
  __esModule: true,
  default: ({ alt }: { alt: string }) => <img alt={alt} />,
}));
jest.mock("@/components/Analytics", () => ({
  __esModule: true,
  useAnalyticsContext: () => ({ track: () => {} }),
}));
jest.mock("@/lib/analytics", () => ({
  __esModule: true,
  ...jest.requireActual("@/lib/analytics"),
  trackEvent: jest.fn(),
}));

import DiscoverCard from "../../components/DiscoverCard";

// ── the made-up market ───────────────────────────────────────────────────────

const MARKET_ID = 990016896;
const TITLE = "Which parties will sit on the next Harbor council?";
const CHOICES = [
  { id: 11, name: "Quay Party", probability: 0.64 },
  { id: 12, name: "Pier Party", probability: 0.56 },
  { id: 13, name: "Mole Party", probability: 0.48 },
  { id: 14, name: "Jetty Party", probability: 0.34 },
];
/** When the committed prices were read. Built, not written, so no day is in this file. */
const COMMITTED = new Date(Date.UTC(2031, 2, 1, 12, 0, 0));
const at = (ms: number) => new Date(COMMITTED.getTime() + ms).toISOString();
const RECEIVED = 1_000;
const LIFE = 10_000;

type CardChange = {
  displayScale?: number;
  fullField?: boolean;
  allocatedRows?: boolean;
  board?: boolean;
  /** One winner among the four, at these chances, in place of four separate choices. */
  race?: number[];
  /** A board listed by day: how many days after the reading each choice's day falls. */
  days?: number[];
};

function card(change: CardChange = {}): FeedItem {
  const choices = CHOICES.map((choice, index) => ({
    ...choice,
    probability: change.race?.[index] ?? choice.probability,
  }));
  return cardOf(choices, change);
}

function cardOf(CHOICES: { id: number; name: string; probability: number }[], change: CardChange): FeedItem {
  const rows = CHOICES.map((choice, index) => ({
    label: choice.name,
    probability: choice.probability,
    movement: null,
    ...(change.allocatedRows ? { rendered_percent: [64, 56, 48, 34][index] } : {}),
    ...(change.days ? { date: at(change.days[index] * 24 * 3600 * 1000).slice(0, 10) } : {}),
  }));
  return {
    type: "futures",
    score: 88,
    reason: "",
    headline: "",
    data: {
      id: MARKET_ID,
      name: TITLE,
      source: "kalshi",
      status: "open",
      display_scale: change.displayScale ?? 1,
      full_field_rendered: change.fullField ?? false,
      llm_sport_category: "politics",
      sport_name: null,
      resolution_date: at(400 * 24 * 3600 * 1000),
      price_observed_at: at(0),
      top_outcomes: CHOICES.slice(0, 3).map((choice) => ({
        id: choice.id,
        name: choice.name,
        probability: choice.probability,
        rendered_percent: Math.round(choice.probability * 100),
        price_observed_at: at(0),
        movement: null,
      })),
      outcome_count: 4,
      market_tier: 2,
      confidence_tier: "low",
      discover_card:
        change.board === false
          ? null
          : {
              suggested_format: "outcome_distribution",
              distribution_outcomes: rows,
              remaining_outcome_count: 0,
              field_is_a_race: change.race !== undefined,
              ...(change.days ? { distribution_order: "chronological" } : {}),
            },
    } as unknown as FeedFuturesData,
  } as unknown as FeedItem;
}

type FrameChange = { outcomeId?: number; observedMs?: number; source?: string; seq?: number };

/** One `market_preview` event as the stream sends it: a string of JSON. */
function frame(p: number, change: FrameChange = {}): string {
  return JSON.stringify({
    type: "market_preview",
    preview: true,
    market_id: MARKET_ID,
    source: change.source ?? "kalshi",
    seq: change.seq ?? 1,
    ttl_ms: LIFE,
    outcomes: [
      { outcome_id: change.outcomeId ?? 11, p, observed_at: at(change.observedMs ?? 1_000) },
    ],
  });
}

/** The page's own three steps for a frame received at `RECEIVED`, read at `now`. */
function overlaid(item: FeedItem, raw: string | null, now: number): FeedItem {
  let states: MarketPreviews = {};
  if (raw !== null) {
    const parsed = parseMarketPreview(raw);
    expect(parsed).not.toBeNull();
    states = applyMarketPreview(states, parsed!, RECEIVED);
  }
  const groups: DiscoverGroupedItem[] = [{ type: "single", item }];
  return overlayMarketPreviews(groups, states, now)[0].item!;
}

const topOf = (item: FeedItem) => (item.data as FeedFuturesData).top_outcomes;

// ── reading one rendered card ────────────────────────────────────────────────

let container: HTMLDivElement | null = null;
let root: Root | null = null;

function cleanup() {
  if (root) act(() => root!.unmount());
  container?.remove();
  root = null;
  container = null;
}

/** The percent the board prints on the row of this answer. */
function rowPercent(answer: string): string {
  const label = container!.querySelector(`[title="${answer}"]`);
  expect(label).not.toBeNull();
  const row = label!.closest("div.grid");
  expect(row).not.toBeNull();
  const cells = Array.from(row!.querySelectorAll("span.tabular-nums"))
    .map((cell) => cell.textContent ?? "")
    .filter((text) => text.endsWith("%"));
  expect(cells).toHaveLength(1);
  return cells[0];
}

function setShareSheet(share: jest.Mock | undefined) {
  Object.defineProperty(navigator, "share", { configurable: true, value: share });
}

function shareButton(): HTMLButtonElement {
  const button = container!.querySelector<HTMLButtonElement>('button[aria-label="Share this card"]');
  expect(button).not.toBeNull();
  return button!;
}

/** Render the card and press Share twice: with the system sheet, then without it. */
async function shown(item: FeedItem): Promise<{ share: string; copy: string; format: string }> {
  const share = jest.fn().mockResolvedValue(undefined);
  const writeText = jest.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => {
    root!.render(<DiscoverCard groupedItem={{ type: "single", item } as DiscoverGroupedItem} />);
  });
  const format =
    container.querySelector("[data-card-format]")?.getAttribute("data-card-format") ?? "";

  setShareSheet(share);
  await act(async () => shareButton().click());
  expect(share).toHaveBeenCalledTimes(1);
  expect(writeText).not.toHaveBeenCalled();

  setShareSheet(undefined);
  await act(async () => shareButton().click());
  expect(writeText).toHaveBeenCalledTimes(1);
  const copied = String(writeText.mock.calls[0][0]);
  const [copy, link] = copied.split("\n");
  expect(link).toContain(`/futures/${MARKET_ID}`);
  return { share: String(share.mock.calls[0][0].text), copy, format };
}

/** "…: Quay Party is at 64%." -> ["Quay Party", "64%"], for whichever answer is named. */
function named(message: string): { answer: string; percent: string } {
  const answer = CHOICES.find((choice) => message.includes(choice.name));
  const percent = message.match(/\d+%/);
  expect(answer).toBeDefined();
  expect(percent).not.toBeNull();
  return { answer: answer!.name, percent: percent![0] };
}

beforeAll(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});

beforeEach(() => {
  jest.useFakeTimers({ now: COMMITTED.getTime() + 60_000 });
});

afterEach(() => {
  cleanup();
  jest.useRealTimers();
  setShareSheet(undefined);
});

// ─────────────────────────────────────────────────────────────────────────────

describe("#16896 — a board's Share and Copy during a live price preview", () => {
  it("before any preview: the row, Share and Copy all say 64%", async () => {
    const read = await shown(overlaid(card(), null, RECEIVED));
    expect(read.format).toBe("leaderboard");
    expect(rowPercent("Quay Party")).toBe("64%");
    expect(read.share).toBe(read.copy);
    expect(named(read.share)).toEqual({ answer: "Quay Party", percent: "64%" });
  });

  describe.each([
    ["a rise to 67%", 0.67, "67%"],
    ["a fall to 61%", 0.61, "61%"],
  ])("%s", (_name, previewed, previewedPercent) => {
    it.each([RECEIVED + 1, RECEIVED + LIFE - 1])(
      "at %i ms the preview is in force, the row reads 64%, and so do Share and Copy",
      async (now) => {
        const item = overlaid(card(), frame(previewed), now);
        // The preview IS in force: without this the three would agree for free.
        expect(topOf(item)[0].probability).toBe(previewed);

        const read = await shown(item);
        expect(read.format).toBe("leaderboard");
        expect(rowPercent("Quay Party")).toBe("64%");
        expect(named(read.share)).toEqual({ answer: "Quay Party", percent: "64%" });
        expect(named(read.copy)).toEqual({ answer: "Quay Party", percent: "64%" });
        expect(read.share).not.toContain(previewedPercent);
        expect(read.copy).not.toContain(previewedPercent);
      },
    );

    it("at 11,000 ms the preview has run out and all three say 64%", async () => {
      const item = overlaid(card(), frame(previewed), RECEIVED + LIFE);
      expect(topOf(item)[0].probability).toBe(0.64);
      const read = await shown(item);
      expect(rowPercent("Quay Party")).toBe("64%");
      expect(named(read.share)).toEqual({ answer: "Quay Party", percent: "64%" });
      expect(read.copy).toBe(read.share);
    });
  });

  it("the message during the preview is, word for word, the message before it", async () => {
    const before = await shown(overlaid(card(), null, RECEIVED));
    cleanup();
    const during = await shown(overlaid(card(), frame(0.67), RECEIVED + 1));
    expect(during.share).toBe(before.share);
    expect(during.copy).toBe(before.copy);
  });

  it("a preview that lifts the second choice past the first: the answer named and its number are one row's", async () => {
    const item = overlaid(card(), frame(0.7, { outcomeId: 12 }), RECEIVED + 1);
    expect(topOf(item)[1].probability).toBe(0.7);
    const read = await shown(item);
    for (const message of [read.share, read.copy]) {
      const { answer, percent } = named(message);
      expect(percent).toBe(rowPercent(answer));
      expect(message).not.toContain("70%");
    }
  });

  it("whatever makes the two lists differ, a row served with its own percent is quoted as printed", async () => {
    // Not a preview: the server's own lists disagree, and the board's rows came with
    // the whole percents to print. The first row reads 63%, and so does the message.
    const item = card({ allocatedRows: true });
    const data = item.data as FeedFuturesData & {
      discover_card: { distribution_outcomes: { rendered_percent: number }[] };
    };
    data.discover_card.distribution_outcomes[0].rendered_percent = 63;
    data.top_outcomes[0].probability = 0.67;
    const read = await shown(item);
    expect(read.format).toBe("leaderboard");
    expect(rowPercent("Quay Party")).toBe("63%");
    expect(named(read.share)).toEqual({ answer: "Quay Party", percent: "63%" });
    expect(named(read.copy)).toEqual({ answer: "Quay Party", percent: "63%" });
  });

  it("a board listed by day: the answer named sits on the last row, and the number is that row's", async () => {
    // The favourite's day is the latest, so its row is drawn last. The message still
    // names it, and takes its number from its own row and from no other.
    const item = overlaid(card({ days: [40, 10, 20, 30] }), frame(0.67), RECEIVED + 1);
    expect(topOf(item)[0].probability).toBe(0.67);
    const read = await shown(item);
    const labels = Array.from(container!.querySelectorAll("[title]"))
      .map((label) => label.getAttribute("title"))
      .filter((title) => CHOICES.some((choice) => choice.name === title));
    expect(labels).toEqual(["Pier Party", "Mole Party", "Jetty Party", "Quay Party"]);
    expect(rowPercent("Quay Party")).toBe("64%");
    expect(named(read.share)).toEqual({ answer: "Quay Party", percent: "64%" });
    expect(named(read.copy)).toEqual({ answer: "Quay Party", percent: "64%" });
  });

  it("the message names the first choice served, and a race's second row is not it", async () => {
    // One winner among four: the board prints 59 and 41 so that its two leaders do
    // not own more than the race (#8033). A preview on the second choice changes
    // neither the answer the message names nor that answer's row.
    const race = [0.585, 0.415, 0.0001, 0.0001];
    const item = overlaid(card({ race }), frame(0.7, { outcomeId: 12 }), RECEIVED + 1);
    expect(topOf(item)[1].probability).toBe(0.7);
    const read = await shown(item);
    expect([rowPercent("Quay Party"), rowPercent("Pier Party")]).toEqual(["59%", "41%"]);
    expect(named(read.share)).toEqual({ answer: "Quay Party", percent: "59%" });
    expect(read.copy).toBe(read.share);
  });

  describe("the controls: a preview that is refused changes nothing, and all three agree", () => {
    const controls: [string, FeedItem, string][] = [
      ["an older observation", card(), frame(0.67, { observedMs: -1_000 })],
      ["an observation at the committed instant", card(), frame(0.67, { observedMs: 0 })],
      ["another source", card(), frame(0.67, { source: "polymarket" })],
      ["an unchanged price", card(), frame(0.64)],
      ["a scaled board", card({ displayScale: 100 }), frame(0.67)],
      ["rows the server allocated", card({ allocatedRows: true }), frame(0.67)],
      ["a full field the server allocated", card({ fullField: true }), frame(0.67)],
    ];

    it.each(controls)("%s", async (_name, item, raw) => {
      const during = overlaid(item, raw, RECEIVED + 1);
      expect(topOf(during)[0].probability).toBe(0.64);
      const read = await shown(during);
      const { answer, percent } = named(read.share);
      expect(answer).toBe("Quay Party");
      expect(percent).toBe(rowPercent("Quay Party"));
      expect(read.copy).toBe(read.share);

      cleanup();
      const plain = await shown(overlaid(item, null, RECEIVED + 1));
      expect(read.share).toBe(plain.share);
    });
  });

  it("a card that prints `top_outcomes` itself shows the preview and shares it", async () => {
    // No board: the leader treatment reads the list the preview moves. Share is not
    // pinned to the committed price; it follows what its own card shows.
    const item = overlaid(card({ board: false }), frame(0.67), RECEIVED + 1);
    expect(topOf(item)[0].probability).toBe(0.67);
    const read = await shown(item);
    expect(read.format).not.toBe("leaderboard");
    expect(named(read.share)).toEqual({ answer: "Quay Party", percent: "67%" });
    expect(read.copy).toBe(read.share);
    expect(document.body.textContent).toContain("67%");
  });
});
