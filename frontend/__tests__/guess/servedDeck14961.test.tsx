// THE SERVED DECK ON THE WEBSITE (#14961, Call 177).
//
// The Rodeo and Showdown deal the cards the server hands out (the Daily's
// hand-written slider cards, with numbers read at that moment) and fall back
// to the starter bank the page carries whenever the served cards cannot be had.
//
// What these tests hold in place:
//   • the deck is read card by card: one card the page cannot read is left out
//     and does not cost the others;
//   • fewer than twenty readable cards, an error, a body that is not a deck, or
//     an answer that does not come in time: the page deals its own cards and
//     says when those were read, as before;
//   • with served cards the page prints when they were read, in Pacific time,
//     and no longer calls itself a prototype or says the numbers "do not update";
//   • nothing is dealt before the page knows which cards it deals, and a person
//     who is not signed in costs the server no read;
//   • the promises the pages made on their starter bank still hold on it.

import { minimalDom } from "../helpers/minimalDom";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import RodeoPage from "@/app/guess/rodeo/page";
import ShowdownPage from "@/app/guess/showdown/page";
import { ALL_COPY_BANS, findBannedCopy } from "@/lib/copyBans";
import { RODEO_TOPICS } from "@/lib/guess/rodeo";
import { RODEO_BANK, RODEO_BANK_READ } from "@/lib/guess/rodeoBank";
import { decodeServedDeck, readAtLabel, SERVED_MIN_CARDS, SERVED_WAIT_MS } from "@/lib/guess/rodeoServed";

// The dates in this file are fixed inputs and outputs: the time the server said
// it read the numbers, and the label the page prints for it. The clock is pinned
// so the file reads the same on any day it runs (#14091). Only the date is
// pinned; the timers stay real except in the two tests that move them by hand.
const PINNED_NOW = new Date("2026-12-07T20:00:00Z");
const REAL_TIMERS = [
  "nextTick",
  "setImmediate",
  "clearImmediate",
  "setTimeout",
  "clearTimeout",
  "setInterval",
  "clearInterval",
  "queueMicrotask",
  "performance",
] as const;

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/lib/guess/analytics", () => ({
  __esModule: true,
  trackGuessRodeoCardLock: jest.fn(),
  trackGuessRodeoRunEnd: jest.fn(),
  trackGuessRodeoStartOver: jest.fn(),
  trackGuessShowdownStart: jest.fn(),
  trackGuessShowdownFinish: jest.fn(),
  trackGuessSignInGateShown: jest.fn(),
  trackGuessSignInGateTap: jest.fn(),
}));

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

interface MockAuth {
  user: null;
  isLoading: boolean;
  isAuthenticated: boolean;
  isAuthAvailable: boolean;
  authError: string | null;
  signInWithGoogle: jest.Mock;
  signInWithApple: jest.Mock;
  signOut: jest.Mock;
  getToken: jest.Mock;
}

let mockAuth: MockAuth | null = null;

jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useOptionalAuthContext: () => mockAuth,
}));

function auth(over: Partial<MockAuth> = {}): MockAuth {
  return {
    user: null,
    isLoading: false,
    isAuthenticated: true,
    isAuthAvailable: true,
    authError: null,
    signInWithGoogle: jest.fn(async () => undefined),
    signInWithApple: jest.fn(async () => undefined),
    signOut: jest.fn(async () => undefined),
    getToken: jest.fn(async () => null),
    ...over,
  };
}

type DomNode = {
  tagName?: string;
  textContent: string;
  childNodes: DomNode[];
  parentNode?: { removeChild?: (node: DomNode) => void } | null;
  [extra: string]: unknown;
};

type MinimalDocument = {
  createElement: (tag: string) => DomNode;
  body: { appendChild: (node: DomNode) => void };
};

const minimalDoc = minimalDom.document as unknown as MinimalDocument;

const store = new Map<string, string>();
const localStorageShim = {
  getItem: (k: string) => (store.has(k) ? (store.get(k) as string) : null),
  setItem: (k: string, v: string) => {
    store.set(k, String(v));
  },
  removeItem: (k: string) => {
    store.delete(k);
  },
  clear: () => {
    store.clear();
  },
};

const win = (globalThis as unknown as { window?: Record<string, unknown> }).window ?? {};
Object.assign(win, { localStorage: localStorageShim, scrollTo: jest.fn() });
(globalThis as unknown as { window: Record<string, unknown> }).window = win;
(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function walk(node: DomNode): DomNode[] {
  return [node, ...node.childNodes.flatMap((child) => walk(child))];
}

function byTestId(container: DomNode, testId: string): DomNode | undefined {
  return walk(container).find((node) => node["data-testid"] === testId);
}

async function settle(rounds = 4): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

async function tap(container: DomNode, testId: string): Promise<void> {
  const node = byTestId(container, testId);
  expect({ testId, found: node !== undefined }).toEqual({ testId, found: true });
  const propsKey = Object.keys(node as DomNode).find((k) => k.startsWith("__reactProps$"));
  const onClick = propsKey ? ((node as DomNode)[propsKey] as { onClick?: () => void }).onClick : undefined;
  expect({ testId, tappable: typeof onClick }).toEqual({ testId, tappable: "function" });
  await act(async () => {
    onClick?.();
  });
  await settle();
}

// ── A served answer, as the route gives it ────────────────────────────────────

const READ_AT = "2026-12-07T12:21:39.960662+00:00"; // 4:21 AM in Pacific time, Mon Dec 7
const READ_LABEL = "4:21 AM PT on Mon Dec 7";

function servedCard(n: number, over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    id: `srv-${n}`,
    card_id: n,
    market_id: 900000 + n,
    outcome_id: 9000000 + n,
    topic: RODEO_TOPICS[n % RODEO_TOPICS.length],
    prompt: `A made-up team wins made-up cup number ${n}`,
    sub: `Thirty made-up teams play for cup ${n}. The final is in June.`,
    answer: 5 + ((n * 7) % 90),
    source: "daily_stock",
    tags: { source: "daily_stock" },
    version: 1,
    ...over,
  };
}

function servedBody(count: number, extra: Record<string, unknown>[] = []): Record<string, unknown> {
  return {
    cards: [...Array.from({ length: count }, (_, i) => servedCard(i + 1)), ...extra],
    read_at: READ_AT,
    count: count + extra.length,
    ready_for_switch: false,
  };
}

const SERVED_PROMPTS = new Set(Array.from({ length: 60 }, (_, i) => `A made-up team wins made-up cup number ${i + 1}`));
const BANK_PROMPTS = new Set(RODEO_BANK.map((c) => c.prompt));

type FetchAnswer = { ok: boolean; status: number; json: () => Promise<unknown> };
type FetchArgs = [string, RequestInit?];
type FetchMock = jest.Mock<Promise<FetchAnswer>, FetchArgs>;

function answerWith(body: unknown, status = 200): FetchMock {
  const mock: FetchMock = jest.fn<Promise<FetchAnswer>, FetchArgs>(async () => ({
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  }));
  (globalThis as unknown as { fetch: unknown }).fetch = mock;
  return mock;
}

describe("the served deck, read card by card", () => {
  it("keeps every card it can read", () => {
    const deck = decodeServedDeck(servedBody(24));
    expect(deck?.cards).toHaveLength(24);
    expect(deck?.cards[0]).toEqual({
      id: "srv-1",
      topic: RODEO_TOPICS[1],
      prompt: "A made-up team wins made-up cup number 1",
      sub: "Thirty made-up teams play for cup 1. The final is in June.",
      answer: 12,
      marketId: "900001",
    });
    expect(deck?.readAt).toBe(READ_AT);
  });

  it("leaves out a card it cannot read and keeps the rest", () => {
    const bad = [
      servedCard(101, { topic: "Chess and darts" }), // a topic this page does not know
      servedCard(102, { answer: 0 }), // an open market never prints 0%
      servedCard(103, { answer: 100 }),
      servedCard(104, { answer: 41.5 }), // not a whole percent
      servedCard(105, { answer: "41" }),
      servedCard(106, { prompt: "   " }), // no words
      servedCard(107, { id: "" }),
      servedCard(108, { id: 108 }), // an id the device cannot remember as text
      servedCard(3), // the same card twice
      null,
      "a string where a card should be",
    ] as Record<string, unknown>[];
    const deck = decodeServedDeck(servedBody(22, bad));
    expect(deck?.cards.map((c) => c.id)).toEqual(Array.from({ length: 22 }, (_, i) => `srv-${i + 1}`));
  });

  it("is no deck at all with fewer readable cards than two Showdown rounds", () => {
    expect(SERVED_MIN_CARDS).toBe(20);
    expect(decodeServedDeck(servedBody(SERVED_MIN_CARDS))?.cards).toHaveLength(20);
    expect(decodeServedDeck(servedBody(SERVED_MIN_CARDS - 1))).toBeNull();
    expect(decodeServedDeck(servedBody(19, [servedCard(200, { answer: 0 })]))).toBeNull();
  });

  it("is no deck when the answer is not one", () => {
    expect(decodeServedDeck(null)).toBeNull();
    expect(decodeServedDeck("Rodeo card bank unavailable.")).toBeNull();
    expect(decodeServedDeck({ detail: "Rodeo card bank unavailable." })).toBeNull();
    expect(decodeServedDeck({ ...servedBody(24), cards: "many" })).toBeNull();
    expect(decodeServedDeck({ ...servedBody(24), read_at: undefined })).toBeNull();
    expect(decodeServedDeck({ ...servedBody(24), read_at: "this morning" })).toBeNull();
  });

  it("prints the time of reading in Pacific time, ending in PT", () => {
    expect(readAtLabel(READ_AT)).toBe(READ_LABEL);
    expect(readAtLabel("2026-12-07T08:05:00Z")).toBe("12:05 AM PT on Mon Dec 7");
    expect(readAtLabel("2026-07-04T19:30:00Z")).toBe("12:30 PM PT on Sat Jul 4");
  });
});

describe("the pages on the served deck", () => {
  let host: DomNode;
  let root: Root | null = null;
  const realFetch = (globalThis as unknown as { fetch?: unknown }).fetch;

  beforeEach(() => {
    jest.useFakeTimers({ doNotFake: [...REAL_TIMERS] }).setSystemTime(PINNED_NOW);
    localStorageShim.clear();
    mockAuth = auth();
    host = minimalDoc.createElement("div");
    minimalDoc.body.appendChild(host);
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host.parentNode?.removeChild?.(host);
    (globalThis as unknown as { fetch?: unknown }).fetch = realFetch;
    jest.useRealTimers();
  });

  async function mount(node: React.ReactElement): Promise<void> {
    await act(async () => {
      root = createRoot(host as unknown as Element);
      root.render(node);
    });
    await settle();
  }

  function rodeoPrompt(): string {
    const card = byTestId(host, "rodeo-card") as DomNode;
    return walk(card).find((n) => n.tagName?.toLowerCase() === "h2")?.textContent ?? "";
  }

  it("the Rodeo deals a served card and says when its number was read", async () => {
    const fetchMock = answerWith(servedBody(24));
    await mount(<RodeoPage />);

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(String(fetchMock.mock.calls[0][0])).toMatch(/\/api\/guess\/rodeo\/cards\?limit=120$/);
    expect(SERVED_PROMPTS.has(rodeoPrompt())).toBe(true);
    expect(BANK_PROMPTS.has(rodeoPrompt())).toBe(false);
    const note = byTestId(host, "rodeo-footnote")?.textContent ?? "";
    expect(note).toContain(`The numbers on these cards were read at ${READ_LABEL}.`);
    expect(note).not.toContain("do not update");
    expect(note).not.toContain("A prototype");
    expect(note).not.toContain("saved on this device");
    expect(note).not.toContain("saved to your account");
    expect(note).not.toContain("counted with no name on them");
    expect(findBannedCopy(host.textContent, ALL_COPY_BANS)).toEqual([]);
  });

  it("the Rodeo's reveal is the served card's own number", async () => {
    answerWith(servedBody(24));
    await mount(<RodeoPage />);
    const prompt = rodeoPrompt();
    const n = Number(prompt.replace(/\D+/g, ""));
    await tap(host, "rodeo-lock");
    expect(byTestId(host, "rodeo-track")?.textContent).toContain(`World ${5 + ((n * 7) % 90)}%`);
  });

  it.each([
    ["the bank is not there yet (503)", { detail: "Rodeo card bank unavailable." }, 503],
    ["the answer is not a deck", { cards: [] as unknown[], read_at: READ_AT }, 200],
    ["too few cards can be read", servedBody(SERVED_MIN_CARDS - 1), 200],
  ])("the Rodeo deals its own cards when %s", async (_name, body, status) => {
    answerWith(body, status);
    await mount(<RodeoPage />);
    expect(BANK_PROMPTS.has(rodeoPrompt())).toBe(true);
    expect(byTestId(host, "rodeo-footnote")?.textContent).toContain(`read at ${RODEO_BANK_READ} and do not update`);
  });

  it("the Rodeo deals its own cards when the request fails outright", async () => {
    (globalThis as unknown as { fetch: unknown }).fetch = jest.fn(async () => {
      throw new TypeError("Failed to fetch");
    });
    await mount(<RodeoPage />);
    expect(BANK_PROMPTS.has(rodeoPrompt())).toBe(true);
  });

  it("nothing is dealt while the served cards are awaited, and the wait has an end", async () => {
    jest.useFakeTimers({ now: PINNED_NOW });
    (globalThis as unknown as { fetch: unknown }).fetch = jest.fn(() => new Promise(() => undefined));
    await mount(<RodeoPage />);

    expect(byTestId(host, "guess-deck-opening")?.textContent).toBe("Opening.");
    expect(byTestId(host, "rodeo-card")).toBeUndefined();
    expect(byTestId(host, "rodeo-lock")).toBeUndefined();

    await act(async () => {
      jest.advanceTimersByTime(SERVED_WAIT_MS - 1);
    });
    expect(byTestId(host, "rodeo-card")).toBeUndefined();

    await act(async () => {
      jest.advanceTimersByTime(1);
    });
    await settle();
    expect(byTestId(host, "guess-deck-opening")).toBeUndefined();
    expect(BANK_PROMPTS.has(rodeoPrompt())).toBe(true);
    expect(byTestId(host, "rodeo-footnote")?.textContent).toContain("do not update");
  });

  it("a late answer does not change the deck under a person", async () => {
    jest.useFakeTimers({ now: PINNED_NOW });
    let answer: (value: unknown) => void = () => undefined;
    (globalThis as unknown as { fetch: unknown }).fetch = jest.fn(
      () =>
        new Promise((resolve) => {
          answer = resolve;
        }),
    );
    await mount(<RodeoPage />);
    await act(async () => {
      jest.advanceTimersByTime(SERVED_WAIT_MS);
    });
    await settle();
    const dealt = rodeoPrompt();
    expect(BANK_PROMPTS.has(dealt)).toBe(true);

    await act(async () => {
      answer({ ok: true, status: 200, json: async () => servedBody(24) });
    });
    await settle();
    expect(rodeoPrompt()).toBe(dealt);
    expect(byTestId(host, "rodeo-footnote")?.textContent).toContain("do not update");
  });

  it("a person who is not signed in reaches Rodeo directly and reads the served deck (#15369 748: A)", async () => {
    const fetchMock = answerWith(servedBody(24));
    mockAuth = auth({ isAuthenticated: false });
    await mount(<RodeoPage />);
    expect(byTestId(host, "guess-gate-ask")).toBeUndefined();
    expect(byTestId(host, "rodeo-lock")).toBeDefined();
    expect(fetchMock).toHaveBeenCalled();
  });

  it("Showdown deals ten served cards, none twice, and says when their numbers were read", async () => {
    answerWith(servedBody(24));
    await mount(<ShowdownPage />);
    expect(byTestId(host, "showdown-setup")).toBeDefined();
    const note = byTestId(host, "showdown-footnote")?.textContent ?? "";
    expect(note).toContain(`read at ${READ_LABEL}.`);
    expect(note).not.toContain("do not update");
    expect(note).not.toContain("A prototype");

    await tap(host, "showdown-start");
    const seen: string[] = [];
    for (let i = 0; i < 10; i += 1) {
      const card = byTestId(host, "showdown-card") as DomNode;
      const prompt = walk(card).find((n) => n.tagName?.toLowerCase() === "h2")?.textContent ?? "";
      expect(SERVED_PROMPTS.has(prompt)).toBe(true);
      seen.push(prompt);
      await tap(host, "showdown-show");
      await tap(host, "showdown-next");
    }
    expect(new Set(seen).size).toBe(10);
    expect(byTestId(host, "showdown-final")).toBeDefined();
    // 24 served, 10 dealt: the next ten are all new.
    expect(byTestId(host, "showdown-again")?.textContent).toBe("Same players, ten new cards");
  });

  it("Showdown deals its own cards when the served ones cannot be had", async () => {
    answerWith({ detail: "Rodeo card bank unavailable." }, 503);
    await mount(<ShowdownPage />);
    expect(byTestId(host, "showdown-footnote")?.textContent).toContain(`read at ${RODEO_BANK_READ} and do not update`);
    await tap(host, "showdown-start");
    const card = byTestId(host, "showdown-card") as DomNode;
    const prompt = walk(card).find((n) => n.tagName?.toLowerCase() === "h2")?.textContent ?? "";
    expect(BANK_PROMPTS.has(prompt)).toBe(true);
  });
});

describe("the promises the pages made on their starter bank still hold on it", () => {
  let host: DomNode;
  let root: Root | null = null;
  const NOT_BETTING = "Nothing to bet, nothing to buy. Just a fun quiz.";

  beforeEach(() => {
    localStorageShim.clear();
    mockAuth = null; // no sign-in on the page at all: the game is shown
    answerWith({ detail: "Rodeo card bank unavailable." }, 503);
    host = minimalDoc.createElement("div");
    minimalDoc.body.appendChild(host);
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host.parentNode?.removeChild?.(host);
  });

  async function mount(node: React.ReactElement): Promise<void> {
    await act(async () => {
      root = createRoot(host as unknown as Element);
      root.render(node);
    });
    await settle();
  }

  it("the Rodeo opens on a card and a slider at 50%, says it is not betting, and says its numbers do not update", async () => {
    await mount(<RodeoPage />);
    const text = host.textContent;
    expect(BANK_PROMPTS.has(walk(byTestId(host, "rodeo-card") as DomNode).find((n) => n.tagName?.toLowerCase() === "h2")?.textContent ?? "")).toBe(true);
    expect(text).toContain("What chance does the world give this?");
    expect(byTestId(host, "rodeo-guess")?.textContent).toBe("50%");
    expect(text).toContain(NOT_BETTING);
    expect(text).toContain(`read at ${RODEO_BANK_READ} and do not update`);
    expect(text).not.toContain("saved on this device");
    expect(text).not.toContain("stay on this device");
    expect(byTestId(host, "rodeo-lock")).toBeDefined();
    expect(byTestId(host, "rodeo-verdict")).toBeUndefined();
    expect(findBannedCopy(text, ALL_COPY_BANS)).toEqual([]);
  });

  it("Showdown opens on who is playing, says it is not betting, and has no clock", async () => {
    await mount(<ShowdownPage />);
    const text = host.textContent;
    expect(text).toContain("Who is playing?");
    expect(text).toContain(NOT_BETTING);
    expect(text).toContain("No clock");
    expect(text).toContain("Pure Luck plays too: a random whole number from 0 to 100 on every card, and it never sees the answer.");
    expect(byTestId(host, "showdown-start")).toBeDefined();
    expect(findBannedCopy(text, ALL_COPY_BANS)).toEqual([]);
  });
});
