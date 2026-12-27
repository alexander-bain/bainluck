import { minimalDom } from "../helpers/minimalDom";
import { playFiles } from "../helpers/playSource";
import fs from "fs";
import path from "path";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

type DomNode = {
  tagName?: string;
  textContent: string;
  childNodes: DomNode[];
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
  location: { href: "https://bainluck.com/guess", pathname: "/guess", search: "", hash: "" },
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
import { _resetFunnelQueueForTest } from "@/lib/funnelCount";
import { COIN_NAME } from "@/lib/guess/engine";
import { shareMessage } from "@/lib/guess/link";
import { GUESS_PACK } from "@/lib/guess/pack";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAILY_PACK: GamePack = { ...GUESS_PACK, id: "2026-12-04", code: "p145" };

function walk(node: DomNode): DomNode[] {
  return [node, ...node.childNodes.flatMap((child) => walk(child))];
}

function findByTestId(container: DomNode, testId: string): DomNode | undefined {
  return walk(container).find((node) => node["data-testid"] === testId);
}

function invokeClick(node: DomNode): void {
  const propsKey = Object.keys(node).find((k) => k.startsWith("__reactProps$"));
  const onClick = propsKey
    ? (node[propsKey] as { onClick?: () => unknown }).onClick
    : undefined;
  if (!onClick) {
    throw new Error(`Missing React onClick handler on <${node.tagName ?? "?"}>`);
  }
  onClick();
}

function invokeSlider(node: DomNode, value: string): void {
  const propsKey = Object.keys(node).find((k) => k.startsWith("__reactProps$"));
  const onChange = propsKey
    ? (node[propsKey] as { onChange?: (e: { target: { value: string } }) => unknown }).onChange
    : undefined;
  if (!onChange) {
    throw new Error("Missing slider onChange handler");
  }
  onChange({ target: { value } });
}

async function flushUi(rounds = 3): Promise<void> {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

async function answerCardOne(host: DomNode): Promise<void> {
  const tapBtn = findByTestId(host, "tap-0");
  if (tapBtn) {
    await act(async () => {
      invokeClick(tapBtn);
    });
  } else {
    const slider = walk(host).find((n) => n.tagName?.toLowerCase() === "input" && n.type === "range");
    if (!slider) throw new Error("Missing card 1 answer control");
    await act(async () => {
      invokeSlider(slider, "50");
    });
  }
  const lockBtn = findByTestId(host, "lock-button");
  if (!lockBtn) throw new Error("Missing lock-button");
  await act(async () => {
    invokeClick(lockBtn);
  });
  await flushUi();
}

function mockJsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

describe("#14729 rows 7, 8, 9 — first screen line without dice, Pure Luck, once-per-browser bet check", () => {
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
    _resetFunnelQueueForTest();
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

  it("row 7 & 8: first screen removes dice, shows 'Nothing to bet, nothing to buy.', and names Pure Luck", async () => {
    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi();

    expect(host.textContent).toContain("Oddly Fun");
    expect(host.textContent).toContain("15 cards in 3 steps.");
    expect(host.textContent).toContain("Guess what the world thinks will happen. Beat Pure Luck, then beat the people you know.");
    expect(host.textContent).not.toContain("Just for fun");
    expect(host.textContent).toContain("Nothing to bet, nothing to buy.");
    expect(host.textContent).not.toContain("🎲");
    expect(walk(host).some((n) => n.tagName?.toLowerCase() === "svg" || n.tagName?.toLowerCase() === "img")).toBe(true);
    expect(host.textContent).toContain(
      "Pure Luck plays too. It picks at random on every card. Beat it.",
    );

    expect(COIN_NAME).toBe("Pure Luck");
    expect(shareMessage([{ name: "Ann", points: 100 }], 80, "https://bainluck.com/guess")).toContain(
      "That beats Pure Luck by 20.",
    );

    for (const rel of [...playFiles("app/guess/DailyGame.tsx"), "lib/guess/engine.ts", "lib/guess/roast.ts", "lib/guess/link.ts"]) {
      const raw = fs.readFileSync(path.join(__dirname, "../..", rel), "utf8");
      const code = raw.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/.*$/gm, "");
      expect({ rel, hasOldName: code.includes("The Coin") }).toEqual({ rel, hasOldName: false });
    }
  });

  it("row 9 + 11 (Yes path): asks before card 1 on first visit, replies 'Nope. Nothing to bet, nothing to buy.', records bet_check_yes, begins card 1 cleanly, never repeats", async () => {
    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi();

    const startBtn = findByTestId(host, "start-button");
    if (!startBtn) throw new Error("Missing start-button");
    await act(async () => {
      invokeClick(startBtn);
    });
    await flushUi();

    const gate = findByTestId(host, "bet-check-gate");
    expect(gate).toBeDefined();
    expect(gate?.textContent).toContain("Quick one before you start: can you bet on anything here?");
    expect(findByTestId(host, "board")).toBeUndefined();
    expect(findByTestId(host, "bet-check-steps")).toBeUndefined();
    expect(findByTestId(host, "card")).toBeUndefined();

    const yesBtn = findByTestId(host, "bet-check-yes");
    if (!yesBtn) throw new Error("Missing bet-check-yes");
    await act(async () => {
      invokeClick(yesBtn);
    });
    await flushUi();

    // 699: A — one tap on Yes goes straight to card 1 with the answer line above card 1.
    expect(findByTestId(host, "bet-check-gate")).toBeUndefined();
    expect(findByTestId(host, "bet-check-begin")).toBeUndefined();
    expect(findByTestId(host, "card")).toBeDefined();
    expect(findByTestId(host, "bet-check-reply")?.textContent).toBe(
      "Nope: nothing to bet, nothing to buy. You just guess.",
    );
    expect(postedSteps).toContain("bet_check_yes");

    await answerCardOne(host);
    expect(findByTestId(host, "bet-check-gate")).toBeUndefined();
    expect(findByTestId(host, "bet-check-reply")).toBeUndefined();

    const nextBtn = findByTestId(host, "next-button");
    if (!nextBtn) throw new Error("Missing next-button");
    await act(async () => {
      invokeClick(nextBtn);
    });
    await flushUi();

    // New mount / next game on same browser never asks again
    await act(async () => {
      root?.unmount();
    });
    localStorageShim.removeItem(`bainluck_guess_v1:${DAILY_PACK.id}`);
    host = (minimalDom.document as unknown as {
      createElement: (tag: string) => DomNode;
    }).createElement("div");
    root = createRoot(host as unknown as Element);
    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi();
    await act(async () => {
      invokeClick(findByTestId(host, "start-button")!);
    });
    await flushUi();
    expect(findByTestId(host, "bet-check-gate")).toBeUndefined();
    expect(findByTestId(host, "card")).toBeDefined();
  });

  it("row 9 + 11 (No path): replies 'Right: nothing to bet, nothing to buy. You just guess.' above card 1 and records bet_check_no", async () => {
    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi();
    await act(async () => {
      invokeClick(findByTestId(host, "start-button")!);
    });
    await flushUi();

    const noBtn = findByTestId(host, "bet-check-no");
    if (!noBtn) throw new Error("Missing bet-check-no");
    await act(async () => {
      invokeClick(noBtn);
    });
    await flushUi();

    expect(findByTestId(host, "card")).toBeDefined();
    expect(findByTestId(host, "bet-check-reply")?.textContent).toBe(
      "Right: nothing to bet, nothing to buy. You just guess.",
    );
    expect(postedSteps).toContain("bet_check_no");
  });
});
