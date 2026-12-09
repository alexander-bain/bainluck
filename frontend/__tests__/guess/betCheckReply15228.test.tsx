import { minimalDom } from "../helpers/minimalDom";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import type { GamePack } from "@/lib/guess/types";

type DomNode = {
  tagName?: string;
  textContent: string;
  childNodes: DomNode[];
  [extra: string]: unknown;
};

const win = (globalThis as unknown as { window: Record<string, unknown> }).window ?? {};
const doc = minimalDom.document as unknown as {
  createElement: (tag: string) => DomNode;
};

const localStore = new Map<string, string>();
const localStorageShim = {
  getItem: (k: string) => localStore.get(k) ?? null,
  setItem: (k: string, v: string) => {
    localStore.set(k, v);
  },
  removeItem: (k: string) => {
    localStore.delete(k);
  },
  clear: () => {
    localStore.clear();
  },
  key: (i: number) => Array.from(localStore.keys())[i] ?? null,
  get length() {
    return localStore.size;
  },
};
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

const recordedSteps: string[] = [];

jest.mock("next/navigation", () => ({
  __esModule: true,
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), prefetch: jest.fn() }),
}));

jest.mock("@/hooks", () => ({
  __esModule: true,
  usePageTracking: () => undefined,
  useScrollDepth: () => undefined,
  useEngagementTime: () => undefined,
}));

jest.mock("@/lib/funnelCount", () => ({
  __esModule: true,
  recordFunnelStep: (door: string, step: string) => {
    recordedSteps.push(`${door}:${step}`);
  },
  checkAndRecordFunnelReturn: () => undefined,
}));

jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useOptionalAuthContext: () => ({
    user: null,
    isAuthenticated: false,
    isLoading: false,
    isAuthAvailable: false,
    authError: null,
    signInWithGoogle: jest.fn(),
    signInWithApple: jest.fn(),
  }),
}));

import ChanceGame, { formatBetCheckReply } from "@/app/guess/ChanceGame";

const SAMPLE_PACK: GamePack = {
  id: "daily-15228-test",
  code: "t1",
  asOf: "Afternoon edition",
  perRound: 1,
  steps: [
    { name: "Warm-up", how: "Tap above or below 50%." },
  ],
  topics: ["Tech"],
  cards: [
    {
      id: "c-1",
      kind: "side",
      flavor: "side",
      ours: false,
      topic: "Tech",
      emoji: "🤖",
      prompt: "Will Apex Robotics ship HomeBot first?",
      sub: "Prototype unveiled.",
      short: "HomeBot first",
      context: "Apex Robotics is racing two rivals to ship a home assistant.",
      extras: [],
      answer: 62,
    },
  ],
};

function walk(node: DomNode): DomNode[] {
  return [node, ...node.childNodes.flatMap((child) => walk(child))];
}

function getProps(node: DomNode): Record<string, unknown> {
  const key = Object.keys(node).find((k) => k.startsWith("__reactProps$"));
  return key ? ((node[key] as Record<string, unknown>) ?? {}) : {};
}

function findByTestId(root: DomNode, testId: string): DomNode | undefined {
  return walk(root).find((node) => getProps(node)["data-testid"] === testId);
}

function invokeClick(node: DomNode): void {
  const onClick = getProps(node).onClick as (() => unknown) | undefined;
  if (!onClick) throw new Error("Missing onClick");
  onClick();
}

async function flushUi(): Promise<void> {
  for (let i = 0; i < 4; i++) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

describe("#15228 Decision 725: D / Call 246 reply before card 1", () => {
  let host: DomNode;
  let root: Root | null;

  beforeEach(() => {
    localStorageShim.clear();
    recordedSteps.length = 0;
    win.location = {
      origin: "https://bainluck.com",
      href: "https://bainluck.com/guess?from=start",
      pathname: "/guess",
      search: "?from=start",
      hash: "",
    };
    win.matchMedia = () => ({
      matches: false,
      addEventListener: () => {},
      removeEventListener: () => {},
    });
    win.fetch = jest.fn(async () => ({
      ok: true,
      json: async () => ({ entries: [] }),
    }));
    host = doc.createElement("div");
    root = createRoot(host as unknown as Element);
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
    }
  });

  it("formatBetCheckReply formats exact Call 246 strings for Yes+number, Yes+null, out-of-range, and No", () => {
    expect(formatBetCheckReply("yes", 23)).toBe(
      "Many people say yes (23% so far). Nope: nothing to bet, nothing to buy. You just guess.",
    );
    expect(formatBetCheckReply("yes", null)).toBe(
      "Nope: nothing to bet, nothing to buy. You just guess.",
    );
    expect(formatBetCheckReply("yes", 9)).toBe(
      "Nope: nothing to bet, nothing to buy. You just guess.",
    );
    expect(formatBetCheckReply("yes")).toBe(
      "Nope: nothing to bet, nothing to buy. You just guess.",
    );
    expect(formatBetCheckReply("no", 23)).toBe(
      "Right: nothing to bet, nothing to buy. You just guess.",
    );
    expect(formatBetCheckReply("no", null)).toBe(
      "Right: nothing to bet, nothing to buy. You just guess.",
    );
  });

  it("renders Yes reply with served percentage and keeps 'bet' bold in gate + funnel step", async () => {
    await act(async () => {
      root?.render(<ChanceGame pack={SAMPLE_PACK} betCheckYesPct={23} />);
    });
    await flushUi();

    await act(async () => {
      invokeClick(findByTestId(host, "start-button")!);
    });
    await flushUi();

    const gate = findByTestId(host, "bet-check-gate");
    expect(gate).toBeDefined();
    const boldBet = walk(gate!).find(
      (n) => n.tagName === "STRONG" && n.textContent === "bet",
    );
    expect(boldBet).toBeDefined();

    await act(async () => {
      invokeClick(findByTestId(host, "bet-check-yes")!);
    });
    await flushUi();

    expect(findByTestId(host, "bet-check-reply")?.textContent).toBe(
      "Many people say yes (23% so far). Nope: nothing to bet, nothing to buy. You just guess.",
    );
    expect(recordedSteps).toContain("G:bet_check_yes");
  });

  it("renders Yes reply without first sentence when betCheckYesPct is null", async () => {
    await act(async () => {
      root?.render(<ChanceGame pack={SAMPLE_PACK} betCheckYesPct={null} />);
    });
    await flushUi();

    await act(async () => {
      invokeClick(findByTestId(host, "start-button")!);
    });
    await flushUi();

    await act(async () => {
      invokeClick(findByTestId(host, "bet-check-yes")!);
    });
    await flushUi();

    expect(findByTestId(host, "bet-check-reply")?.textContent).toBe(
      "Nope: nothing to bet, nothing to buy. You just guess.",
    );
    expect(recordedSteps).toContain("G:bet_check_yes");
  });

  it("renders No reply and records bet_check_no unchanged", async () => {
    await act(async () => {
      root?.render(<ChanceGame pack={SAMPLE_PACK} betCheckYesPct={23} />);
    });
    await flushUi();

    await act(async () => {
      invokeClick(findByTestId(host, "start-button")!);
    });
    await flushUi();

    await act(async () => {
      invokeClick(findByTestId(host, "bet-check-no")!);
    });
    await flushUi();

    expect(findByTestId(host, "bet-check-reply")?.textContent).toBe(
      "Right: nothing to bet, nothing to buy. You just guess.",
    );
    expect(recordedSteps).toContain("G:bet_check_no");
  });
});
