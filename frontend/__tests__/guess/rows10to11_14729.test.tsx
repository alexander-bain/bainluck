import { minimalDom } from "../helpers/minimalDom";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

type DomNode = {
  tagName?: string;
  textContent: string;
  childNodes: DomNode[];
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

const clipboardWrite = jest.fn(async (_text?: string) => {});
const nativeShare = jest.fn(async (_data?: { url?: string; text?: string }) => {});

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
import { _resetFunnelQueueForTest } from "@/lib/funnelCount";
import { emptyEntry } from "@/lib/guess/engine";
import { encodeGroup } from "@/lib/guess/link";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer } from "@/lib/guess/storage";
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

function setNavigatorShare(enabled: boolean): void {
  const nav = {
    clipboard: { writeText: clipboardWrite },
    ...(enabled ? { share: nativeShare } : {}),
  };
  Object.defineProperty(globalThis, "navigator", { value: nav, configurable: true });
  win.navigator = nav;
}

function mockJsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

describe("#14729 rows 10 and 11 — phone share sheet (652: A) and pre-card-1 bet check (653: C)", () => {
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
    clipboardWrite.mockClear();
    nativeShare.mockClear();
    setNavigatorShare(false);
    win.location = {
      origin: "https://bainluck.com",
      href: "https://bainluck.com/guess",
      pathname: "/guess",
      search: "",
      hash: "",
    };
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

  it("row 10 (phone state): hides textarea, shows primary 'Send to a friend' + small 'Copy link', passes clean url & short text without url, confirms sent", async () => {
    setNavigatorShare(true);
    saveBetCheckAnswer("no");

    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi();

    const homeSend = findByTestId(host, "home-send-game");
    expect(homeSend).toBeDefined();
    await act(async () => {
      invokeToggle(homeSend!, true);
    });
    await flushUi();

    expect(findByTestId(homeSend!, "home-send-game-panel-text")).toBeUndefined();
    const shareBtn = findByTestId(homeSend!, "home-send-game-panel-share");
    expect(shareBtn).toBeDefined();
    expect(shareBtn?.textContent).toBe("Send to a friend");

    const copyBtn = findByTestId(homeSend!, "home-send-game-panel-copy");
    expect(copyBtn).toBeDefined();
    expect(copyBtn?.textContent).toBe("Copy link");

    await act(async () => {
      invokeClick(shareBtn!);
    });
    await flushUi();

    expect(nativeShare).toHaveBeenCalledTimes(1);
    const arg = nativeShare.mock.calls[0]?.[0] ?? {};
    expect(arg.url).toBe(
      "https://www.bainluck.com/guess?utm_source=share&utm_medium=web&utm_campaign=game&content_type=game&item_id=2026-12-04",
    );
    expect(arg.text).toBe("Think you can beat Pure Luck today?");
    expect(arg.text).not.toContain("http");

    const sentMsg = findByTestId(homeSend!, "home-send-game-panel-sent");
    expect(sentMsg?.textContent).toBe("Sent.");

    await act(async () => {
      invokeClick(copyBtn!);
    });
    await flushUi();
    expect(clipboardWrite).toHaveBeenCalledWith(
      "https://www.bainluck.com/guess?utm_source=share&utm_medium=web&utm_campaign=game&content_type=game&item_id=2026-12-04",
    );
    expect(copyBtn?.textContent).toBe("Link copied");
  });

  it("row 10 (computer state): renders textarea and 'Copy' button when navigator.share is absent", async () => {
    setNavigatorShare(false);

    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi();

    const homeSend = findByTestId(host, "home-send-game");
    await act(async () => {
      invokeToggle(homeSend!, true);
    });
    await flushUi();

    expect(findByTestId(homeSend!, "home-send-game-panel-text")).toBeDefined();
    expect(findByTestId(homeSend!, "home-send-game-panel-share")).toBeUndefined();
    const copyBtn = findByTestId(homeSend!, "home-send-game-panel-copy");
    expect(copyBtn?.textContent).toBe("Copy");
  });

  it("row 11 (friend link arrival): asks pre-card-1 bet question before card 1 for a first-time visitor arriving via #g= link", async () => {
    const friend = emptyEntry(DAILY_PACK, "Maya", "link");
    friend.guesses[0] = 1;
    const hash = `#${encodeGroup(DAILY_PACK, [friend])}`;
    win.location = {
      origin: "https://bainluck.com",
      href: `https://bainluck.com/guess${hash}`,
      pathname: "/guess",
      search: "",
      hash,
    };

    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi();

    expect(findByTestId(host, "earlier-players")).toBeDefined();
    await act(async () => {
      invokeClick(findByTestId(host, "start-button")!);
    });
    await flushUi();

    const gate = findByTestId(host, "bet-check-gate");
    expect(gate).toBeDefined();
    expect(gate?.textContent).toContain("Quick one before you start: can you bet on anything here?");
    expect(findByTestId(host, "card")).toBeUndefined();

    await act(async () => {
      invokeClick(findByTestId(host, "bet-check-no")!);
    });
    await flushUi();
    expect(findByTestId(host, "bet-check-reply")?.textContent).toBe(
      "Right. Nothing to bet, nothing to buy.",
    );
    expect(postedSteps).toContain("bet_check_no");

    await act(async () => {
      invokeClick(findByTestId(host, "bet-check-begin")!);
    });
    await flushUi();
    expect(findByTestId(host, "bet-check-gate")).toBeUndefined();
    expect(findByTestId(host, "card")).toBeDefined();
  });

  it("row 10 (phone state with group): includes the board sentence only when the shared link carries a group", async () => {
    setNavigatorShare(true);
    saveBetCheckAnswer("no");
    win.location = {
      origin: "https://bainluck.com",
      href: "https://bainluck.com/guess?group=grp-42&day=2026-12-04",
      pathname: "/guess",
      search: "?group=grp-42&day=2026-12-04",
      hash: "",
    };

    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} initialGroupCode="grp-42" />);
    });
    await flushUi();

    const homeSend = findByTestId(host, "home-send-game");
    await act(async () => {
      invokeToggle(homeSend!, true);
    });
    await flushUi();

    await act(async () => {
      invokeClick(findByTestId(homeSend!, "home-send-game-panel-share")!);
    });
    await flushUi();

    const arg = nativeShare.mock.calls[0]?.[0] ?? {};
    expect(arg.url).toContain("group=grp-42");
    expect(findByTestId(homeSend!, "home-send-game-panel-sent")?.textContent).toBe(
      "Sent. When they finish, their score shows up on this board.",
    );
  });
});
