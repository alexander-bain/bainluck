import { minimalDom } from "../helpers/minimalDom";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

type DomNode = {
  tagName?: string;
  textContent: string;
  childNodes: DomNode[];
  value?: string;
  placeholder?: string;
  open?: boolean;
  type?: string;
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

const clipboardWrite = jest.fn(async () => {});
const win = (globalThis as unknown as { window: Record<string, unknown> }).window ?? {};
Object.assign(win, {
  localStorage: localStorageShim,
  location: { origin: "https://bainluck.com", href: "https://bainluck.com/guess", pathname: "/guess", search: "", hash: "" },
  history: { replaceState: jest.fn(), pushState: jest.fn() },
  scrollTo: jest.fn(),
  addEventListener: jest.fn(),
  removeEventListener: jest.fn(),
  dispatchEvent: jest.fn(),
  navigator: { clipboard: { writeText: clipboardWrite } },
});
(globalThis as unknown as { window: Record<string, unknown>; localStorage: unknown; navigator: unknown }).window = win;
(globalThis as unknown as { localStorage: unknown }).localStorage = localStorageShim;
Object.defineProperty(globalThis, "navigator", {
  value: { clipboard: { writeText: clipboardWrite } },
  configurable: true,
});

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
import { _resetFunnelQueueForTest } from "@/lib/funnelCount";
import { emptyEntry } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAILY_PACK: GamePack = { ...GUESS_PACK, id: "2026-12-04", code: "p145" };

function walk(node: DomNode): DomNode[] {
  return [node, ...node.childNodes.flatMap((child) => walk(child))];
}

function findByTestId(container: DomNode, testId: string): DomNode | undefined {
  return walk(container).find((node) => node["data-testid"] === testId);
}

function getReactProps(node: DomNode): Record<string, unknown> {
  const key = Object.keys(node).find((k) => k.startsWith("__reactProps$"));
  return key ? (node[key] as Record<string, unknown>) : {};
}

function invokeClick(node: DomNode): void {
  const onClick = getReactProps(node).onClick as (() => unknown) | undefined;
  if (!onClick) {
    throw new Error(`Missing React onClick handler on <${node.tagName ?? "?"}>`);
  }
  onClick();
}

function setInputValue(node: DomNode, value: string): void {
  const onChange = getReactProps(node).onChange as ((e: { target: { value: string } }) => unknown) | undefined;
  if (!onChange) {
    throw new Error("Missing input onChange handler");
  }
  onChange({ target: { value } });
}

function invokeToggle(node: DomNode, open: boolean): void {
  node.open = open;
  const onToggle = getReactProps(node).onToggle as ((e: { currentTarget: { open: boolean } }) => unknown) | undefined;
  if (onToggle) {
    onToggle({ currentTarget: { open } });
  }
}

async function flushUi(rounds = 3): Promise<void> {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

async function answerCurrentCard(host: DomNode): Promise<void> {
  const tapBtn = findByTestId(host, "tap-0");
  if (tapBtn) {
    await act(async () => {
      invokeClick(tapBtn);
    });
  } else {
    const slider = walk(host).find((n) => n.tagName?.toLowerCase() === "input" && n.type === "range");
    if (!slider) throw new Error("Missing card answer control");
    await act(async () => {
      setInputValue(slider, "50");
    });
  }
  const lockBtn = findByTestId(host, "lock-button");
  if (!lockBtn) throw new Error("Missing lock-button");
  await act(async () => {
    invokeClick(lockBtn);
  });
  await flushUi();
}

function makeGuess(card: GamePack["cards"][number]): number {
  if (card.kind === "side" || card.kind === "versus" || card.kind === "four" || card.kind === "leader") {
    return 0;
  }
  return 50;
}

function mockJsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

describe("#14729 rows 2, 3, 4 — waiting screen vs start over, send today's game, second-player copy", () => {
  let host: DomNode;
  let root: Root | null = null;
  let postedSteps: string[];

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
        ],
      })
      .setSystemTime(new Date("2026-12-04T20:00:00Z"));
  });

  afterAll(() => {
    jest.useRealTimers();
  });

  beforeEach(() => {
    localStorageShim.clear();
    saveBetCheckAnswer("no");
    _resetFunnelQueueForTest();
    clipboardWrite.mockClear();
    postedSteps = [];
    host = (minimalDom.document as unknown as {
      createElement: (tag: string) => DomNode;
    }).createElement("div");
    root = createRoot(host as unknown as Element);
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/funnel/count") && init?.body) {
        const payload = JSON.parse(String(init.body)) as { items?: { step: string }[] };
        for (const item of payload.items ?? []) {
          postedSteps.push(item.step);
        }
        return mockJsonResponse(200, { ok: true });
      }
      return mockJsonResponse(200, {});
    }) as unknown as typeof fetch;
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
  });

  it("row 2 & 3 (home): hides start-panel while a saved game is waiting, reveals start-panel on Start over, and keeps Send today's game available", async () => {
    const base = emptyEntry(DAILY_PACK, "Alex", "here");
    saveGame({
      packId: DAILY_PACK.id,
      phase: "play",
      index: 1,
      turn: 0,
      here: [
        {
          ...base,
          guesses: [makeGuess(DAILY_PACK.cards[0]), ...Array(DAILY_PACK.cards.length - 1).fill(null)],
        },
      ],
      link: [],
    });

    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi();

    expect(findByTestId(host, "saved-game")).toBeDefined();
    expect(findByTestId(host, "carry-on")).toBeDefined();
    expect(findByTestId(host, "start-over")).toBeDefined();
    expect(findByTestId(host, "start-panel")).toBeUndefined();
    expect(findByTestId(host, "start-button")).toBeUndefined();

    const homeSend = findByTestId(host, "home-send-game");
    expect(homeSend).toBeDefined();
    expect(homeSend?.textContent).toContain("Send today's game");
    await act(async () => {
      invokeToggle(homeSend!, true);
    });
    await flushUi();
    expect(homeSend?.textContent).toContain("Oddly Fun. Your turn:");
    expect(homeSend?.textContent).toContain(
      "https://www.bainluck.com/guess?c=invite&day=2026-12-04&utm_source=share&utm_medium=web&utm_campaign=game&content_type=game&item_id=2026-12-04",
    );

    await act(async () => {
      invokeClick(findByTestId(host, "start-over")!);
    });
    await flushUi();

    expect(findByTestId(host, "saved-game")).toBeUndefined();
    expect(findByTestId(host, "start-panel")).toBeDefined();
    expect(findByTestId(host, "start-button")).toBeDefined();
  });

  it("row 3 (card reveal) & row 4: second-player copy reads 'Add a second player (optional)', shows pass-the-phone notice only on card 1, and renders Send today's game under reveal", async () => {
    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi();

    const input1 = findByTestId(host, "name-input");
    expect(input1?.placeholder).toBe("Your first name");
    await act(async () => {
      setInputValue(input1!, "Sam");
    });
    await act(async () => {
      invokeClick(findByTestId(host, "add-name-button")!);
    });
    await flushUi();

    const input2 = findByTestId(host, "name-input");
    expect(input2?.placeholder).toBe("Add a second player (optional)");
    await act(async () => {
      setInputValue(input2!, "Pat");
    });
    await act(async () => {
      invokeClick(findByTestId(host, "add-name-button")!);
    });
    await flushUi();

    await act(async () => {
      invokeClick(findByTestId(host, "start-button")!);
    });
    await flushUi();

    const noticeCard1 = findByTestId(host, "pass-phone-notice");
    expect(noticeCard1).toBeDefined();
    expect(noticeCard1?.textContent).toBe("Pass the phone: Sam goes first, then Pat.");

    await answerCurrentCard(host);
    await answerCurrentCard(host);

    const revealSection = findByTestId(host, "reveal");
    expect(revealSection).toBeDefined();
    const revealSend = findByTestId(host, "reveal-send-game");
    expect(revealSend).toBeDefined();
    expect(revealSend?.textContent).toContain("Send today's game");

    await act(async () => {
      invokeToggle(revealSend!, true);
    });
    await flushUi();

    expect(revealSend?.textContent).toContain("They play the same cards and see your answers if you have played any so far.");
    expect(revealSend?.textContent).toContain("Oddly Fun. Your turn:");
    expect(revealSend?.textContent).toContain(
      "https://www.bainluck.com/guess?c=invite&day=2026-12-04&utm_source=share&utm_medium=web&utm_campaign=game&content_type=game&item_id=2026-12-04",
    );
    expect(revealSend?.textContent).toContain("#g=");

    const copyBtn = findByTestId(revealSend!, "reveal-send-game-panel-copy");
    expect(copyBtn).toBeDefined();
    await act(async () => {
      invokeClick(copyBtn!);
    });
    await flushUi();
    expect(clipboardWrite).toHaveBeenCalledTimes(1);
    expect(postedSteps).toContain("invite_sent");

    const nextBtn = findByTestId(host, "next-button");
    expect(nextBtn).toBeDefined();
    await act(async () => {
      invokeClick(nextBtn!);
    });
    await flushUi();

    expect(findByTestId(host, "pass-phone-notice")).toBeUndefined();
  });
});
