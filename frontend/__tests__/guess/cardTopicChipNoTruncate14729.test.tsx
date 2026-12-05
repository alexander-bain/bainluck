import { minimalDom } from "../helpers/minimalDom";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

type DomNode = {
  tagName?: string;
  textContent: string;
  childNodes: DomNode[];
  className?: string;
  [extra: string]: unknown;
};

const rawCreateElement = (
  minimalDom.document as unknown as {
    createElement: (tag: string) => DomNode & { focus?: () => void };
  }
).createElement;
(
  minimalDom.document as unknown as {
    createElement: (tag: string) => DomNode & { focus?: () => void };
  }
).createElement = (tag: string) => {
  const el = rawCreateElement(tag);
  if (!el.focus) el.focus = () => {};
  return el;
};

const store = new Map<string, string>();
const localStorageShim = {
  getItem: (k: string) => (store.has(k) ? store.get(k)! : null),
  setItem: (k: string, v: string) => {
    store.set(k, String(v));
  },
  removeItem: (k: string) => {
    store.delete(k);
  },
  clear: () => {
    store.clear();
  },
  key: (i: number) => Array.from(store.keys())[i] ?? null,
  get length() {
    return store.size;
  },
};

const win = (globalThis as unknown as { window: Record<string, unknown> }).window ?? {};
Object.assign(win, {
  localStorage: localStorageShim,
  location: { origin: "https://bainluck.com", href: "https://bainluck.com/guess", pathname: "/guess", search: "", hash: "" },
  history: { replaceState: jest.fn(), pushState: jest.fn() },
  scrollTo: jest.fn(),
  addEventListener: jest.fn(),
  removeEventListener: jest.fn(),
  dispatchEvent: jest.fn(),
});
(globalThis as unknown as { window: Record<string, unknown>; localStorage: unknown }).window = win;
(globalThis as unknown as { localStorage: unknown }).localStorage = localStorageShim;

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: jest.fn(),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/lib/guess/winChance", () => ({
  winChances: (_pack: unknown, entries: unknown[]) =>
    entries.length === 0 ? [] : entries.map(() => 1 / entries.length),
  winChanceHistory: (_pack: unknown, entries: unknown[], upTo: number) =>
    Array.from({ length: upTo + 1 }, () =>
      entries.length === 0 ? [] : entries.map(() => 1 / entries.length),
    ),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import { emptyEntry } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { GamePack, SideCard } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function walk(node: DomNode): DomNode[] {
  return [node, ...node.childNodes.flatMap((child) => walk(child))];
}

function findByTestId(container: DomNode, testId: string): DomNode | undefined {
  return walk(container).find((node) => node["data-testid"] === testId);
}

function classTokensOf(node: DomNode | undefined): string[] {
  if (!node) return [];
  const propsKey = Object.keys(node).find((k) => k.startsWith("__reactProps$"));
  const props = propsKey ? (node[propsKey] as Record<string, unknown>) : {};
  const raw = String(node.className ?? props.className ?? node.class ?? "");
  return raw.split(/\s+/).filter(Boolean);
}

function invokeClick(node: DomNode): void {
  const key = Object.keys(node).find((k) => k.startsWith("__reactProps$"));
  const props = key ? (node[key] as Record<string, unknown>) : {};
  const onClick = props.onClick as (() => unknown) | undefined;
  if (!onClick) throw new Error("Missing onClick");
  onClick();
}

async function flushUi(rounds = 3): Promise<void> {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

function makeSyntheticCard(index: number, topic: string): SideCard {
  return {
    id: `synthetic-side-${index}`,
    kind: "side",
    flavor: "side",
    ours: false,
    topic,
    emoji: "🧪",
    prompt: "Synthetic card reaches 50% this year",
    short: "Synthetic card",
    context: "Synthetic fixture card for header wrapping.",
    extras: [],
    answer: 42,
  };
}

describe("#14729 follow-up — card topic chip wraps cleanly without truncating on 390px screens", () => {
  let host: DomNode;
  let root: Root | null = null;

  beforeAll(() => {
    jest
      .useFakeTimers({
        doNotFake: [
          "nextTick",
          "setImmediate",
          "clearImmediate",
          "setTimeout",
          "clearTimeout",
          "setInterval",
          "clearInterval",
          "queueMicrotask",
          "performance",
        ],
      })
      .setSystemTime(new Date("2026-12-04T20:00:00Z"));
  });

  afterAll(() => {
    jest.useRealTimers();
  });

  beforeEach(() => {
    localStorageShim.clear();
    host = (minimalDom.document as unknown as { createElement: (tag: string) => DomNode }).createElement("div");
    root = createRoot(host as unknown as Element);
    globalThis.fetch = jest.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => ({}),
    })) as unknown as typeof fetch;
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
  });

  it("allows the header row to wrap and never applies truncate/ellipsis on GUESS_PACK's longest topic", async () => {
    const longestPackTopic = [...GUESS_PACK.topics].sort((a, b) => b.length - a.length)[0];
    expect(longestPackTopic).toBe("Odd stuff");

    const pack: GamePack = {
      ...GUESS_PACK,
      id: "2026-12-04",
      code: "p14729-topic",
      cards: GUESS_PACK.cards.map((_, idx) => makeSyntheticCard(idx, longestPackTopic)),
    };

    saveBetCheckAnswer("no");
    await act(async () => {
      root?.render(<ChanceGame pack={pack} />);
    });
    await flushUi();

    await act(async () => {
      invokeClick(findByTestId(host, "start-button")!);
    });
    await flushUi();

    const row = findByTestId(host, "card-head-row");
    const chip = findByTestId(host, "card-topic-chip");
    const progress = findByTestId(host, "progress");

    expect(row).toBeDefined();
    expect(chip).toBeDefined();
    expect(progress?.textContent).toBe("Easy · 1 of 15");

    const rowTokens = classTokensOf(row);
    const chipTokens = classTokensOf(chip);
    expect(rowTokens).toContain("flex-wrap");
    expect(chipTokens).toContain("shrink-0");
    expect(chipTokens).toContain("whitespace-nowrap");
    expect(chipTokens).not.toContain("truncate");
    expect(chipTokens).not.toContain("overflow-hidden");
    expect(chipTokens).not.toContain("text-ellipsis");
    expect(chip?.textContent).toBe(longestPackTopic);
    expect(chip?.textContent).not.toContain("…");
  });

  it("never truncates a multi-word topic paired with double-digit step progress ('Medium · 10 of 15')", async () => {
    const longTopic = "Entertainment & Culture";
    const pack: GamePack = {
      ...GUESS_PACK,
      id: "2026-12-04",
      code: "p14729-long-topic",
      topics: [longTopic],
      cards: Array.from({ length: 15 }, (_, idx) => makeSyntheticCard(idx, longTopic)),
    };

    saveBetCheckAnswer("no");
    saveGame({
      packId: pack.id,
      phase: "play",
      index: 9,
      turn: 0,
      here: [emptyEntry(pack, "Jordan", "here")],
      link: [],
    });

    await act(async () => {
      root?.render(<ChanceGame pack={pack} />);
    });
    await flushUi();

    await act(async () => {
      invokeClick(findByTestId(host, "carry-on")!);
    });
    await flushUi();

    const row = findByTestId(host, "card-head-row");
    const chip = findByTestId(host, "card-topic-chip");
    const progress = findByTestId(host, "progress");

    expect(progress?.textContent).toBe("Medium · 10 of 15");
    expect(classTokensOf(row)).toContain("flex-wrap");
    const chipTokens = classTokensOf(chip);
    expect(chipTokens).toContain("shrink-0");
    expect(chipTokens).toContain("whitespace-nowrap");
    expect(chipTokens).not.toContain("truncate");
    expect(chip?.textContent).toBe(longTopic);
  });
});
