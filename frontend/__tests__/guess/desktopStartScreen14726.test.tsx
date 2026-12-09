import { minimalDom } from "../helpers/minimalDom";
import React, { act, useEffect } from "react";
import { createRoot, type Root } from "react-dom/client";

type DomNode = {
  tagName?: string;
  textContent: string;
  childNodes: DomNode[];
  className?: string;
  [extra: string]: unknown;
};

const doc = minimalDom.document as unknown as {
  createElement: (tag: string) => DomNode & { focus?: () => void };
};
const rawCreateElement = doc.createElement;
doc.createElement = (tag: string) => {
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
  location: { origin: "https://bainluck.com", href: "https://bainluck.com/guess", pathname: "/guess", hash: "", search: "" },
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
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";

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

async function flushUi(rounds = 3): Promise<void> {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

function setDesktopMatchMedia(initialMatches: boolean): (nextMatches: boolean) => void {
  let matches = initialMatches;
  const listeners = new Set<() => void>();
  const mq = {
    media: "(min-width: 1024px)",
    get matches() {
      return matches;
    },
    addEventListener: (_type: string, cb: () => void) => {
      listeners.add(cb);
    },
    removeEventListener: (_type: string, cb: () => void) => {
      listeners.delete(cb);
    },
    addListener: (cb: () => void) => {
      listeners.add(cb);
    },
    removeListener: (cb: () => void) => {
      listeners.delete(cb);
    },
  };
  win.matchMedia = jest.fn(() => mq);
  return (nextMatches: boolean) => {
    matches = nextMatches;
    for (const cb of listeners) cb();
  };
}

describe("#14726 /guess desktop width layout and phone-free copy", () => {
  let container: DomNode;
  let root: Root | null = null;

  beforeEach(() => {
    localStorage.clear();
    saveBetCheckAnswer("no");
    setDesktopMatchMedia(false);
    globalThis.fetch = jest.fn(async () =>
      ({
        ok: true,
        status: 200,
        json: async () => ({}),
      }) as unknown as Response,
    );
    container = doc.createElement("div");
    root = createRoot(container as unknown as Element);
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root!.unmount();
      });
      root = null;
    }
  });

  it("keeps phone-width (390px) copy and layout completely unchanged", async () => {
    setDesktopMatchMedia(false);
    await act(async () => {
      root!.render(<ChanceGame pack={GUESS_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();

    const text = container.textContent;
    expect(text).toContain("Start");
    expect(text).toContain("Your name on the board (optional)");
    expect(text).toContain("pass one phone around");
    expect(text).toContain("Guess what the world thinks will happen. Beat Pure Luck, then beat the people you know.");
    expect(text).not.toContain("Just for fun");
    expect(text).toContain("Nothing to bet, nothing to buy.");
    expect(text).toContain("Pure Luck plays too.");

    const homeBox = findByTestId(container, "guess-home-container");
    expect(classTokensOf(homeBox)).toContain("max-w-md");
    expect(classTokensOf(findByTestId(container, "steps"))).toContain("space-y-1.5");
  });

  it("uses 1440px desktop grid layout and replaces all 'phone' copy on home without touching ruled lines", async () => {
    setDesktopMatchMedia(true);
    await act(async () => {
      root!.render(<ChanceGame pack={GUESS_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();

    const text = container.textContent;
    expect(text).toContain("Your name on the board (optional)");
    expect(text).toContain("take turns");
    expect(text).toContain("Nothing to bet, nothing to buy.");
    expect(text).toContain("Pure Luck plays too.");
    expect(text).not.toMatch(/phone/i);
    expect(text).not.toMatch(/computer/i);

    const homeTokens = classTokensOf(findByTestId(container, "guess-home-container"));
    expect(homeTokens).toContain("lg:max-w-[1080px]");
    expect(classTokensOf(findByTestId(container, "steps"))).toContain("lg:grid-cols-3");
    expect(classTokensOf(findByTestId(container, "home-notes"))).toContain("lg:grid-cols-3");
  });

  it("removes 'phone' across legacy home, saved-game banner, multi-player turn notice, and results at desktop width", async () => {
    setDesktopMatchMedia(true);

    const remount = async (el: React.ReactElement) => {
      if (root) {
        await act(async () => {
          root!.unmount();
        });
      }
      container = doc.createElement("div");
      root = createRoot(container as unknown as Element);
      await act(async () => {
        root!.render(el);
      });
      await flushUi();
    };

    // 1. Legacy pack home copy (Call 268 removes the trailing "Names stay on ..." sentence)
    await remount(<ChanceGame pack={GUESS_PACK} isLegacyPack={true} isToday={true} />);
    expect(container.textContent).toContain("One name to play alone. Add more to take turns.");
    expect(container.textContent).not.toContain("Names stay on");
    expect(container.textContent).not.toMatch(/phone/i);

    // 2. Saved-game banner (multi-player)
    saveGame({
      packId: GUESS_PACK.id,
      phase: "play",
      index: 2,
      turn: 0,
      here: [emptyEntry(GUESS_PACK, "Jordan", "here"), emptyEntry(GUESS_PACK, "Taylor", "here")],
      link: [],
    });
    await remount(<ChanceGame pack={GUESS_PACK} isLegacyPack={false} isToday={true} />);
    const savedNotice = findByTestId(container, "saved-game")?.textContent ?? "";
    expect(savedNotice).toContain("A game for Jordan and Taylor is waiting in this browser.");
    expect(savedNotice).not.toMatch(/phone/i);

    // 3. Render card 0 directly for two players to inspect turn banner ("Take turns: ...")
    localStorage.clear();
    saveBetCheckAnswer("no");
    saveGame({
      packId: GUESS_PACK.id,
      phase: "play",
      index: 0,
      turn: 0,
      here: [emptyEntry(GUESS_PACK, "Jordan", "here"), emptyEntry(GUESS_PACK, "Taylor", "here")],
      link: [],
    });
    await remount(<ChanceGame pack={GUESS_PACK} isLegacyPack={false} isToday={true} />);
    const carry0 = findByTestId(container, "carry-on");
    const pk0 = carry0 ? Object.keys(carry0).find((k) => k.startsWith("__reactProps$")) : undefined;
    await act(async () => {
      ((pk0 ? (carry0![pk0] as { onClick?: () => void }).onClick : undefined))?.();
    });
    await flushUi();
    const turnBanner = findByTestId(container, "pass-phone-notice")?.textContent ?? "";
    expect(turnBanner).toBe("Take turns: Jordan goes first, then Taylor.");

    // 4. Results screen -> "Someone else's turn"
    const finished = {
      ...emptyEntry(GUESS_PACK, "Jordan", "here"),
      guesses: GUESS_PACK.cards.map((c) => fullGuess(c)),
      times: GUESS_PACK.steps.map(() => 5),
    };
    localStorage.clear();
    saveBetCheckAnswer("no");
    saveGame({
      packId: GUESS_PACK.id,
      phase: "results",
      index: GUESS_PACK.cards.length - 1,
      turn: 0,
      here: [finished],
      link: [],
    });
    await remount(<ChanceGame pack={GUESS_PACK} isLegacyPack={false} isToday={true} />);
    const againBtn = findByTestId(container, "again-button")?.textContent ?? "";
    expect(againBtn).toBe("Someone else's turn");
  });

  it("updates copy dynamically when viewport crosses the 1024px breakpoint", async () => {
    const fireResize = setDesktopMatchMedia(false);
    await act(async () => {
      root!.render(<ChanceGame pack={GUESS_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();
    expect(container.textContent).toContain("pass one phone around");

    await act(async () => {
      fireResize(true);
    });
    await flushUi();
    expect(container.textContent).toContain("take turns");
    expect(container.textContent).not.toMatch(/phone/i);
  });

  it("renders desktop copy on the very first client frame before any useEffect runs", async () => {
    setDesktopMatchMedia(true);
    let effectRan = false;
    let effectRanAtCommit: boolean | null = null;
    let capturedTextBeforeEffects = "";

    function FirstFrameProbe() {
      useEffect(() => {
        effectRan = true;
      }, []);

      return (
        <div
          ref={(el) => {
            if (el && effectRanAtCommit === null) {
              effectRanAtCommit = effectRan;
              capturedTextBeforeEffects = (el as unknown as DomNode).textContent;
            }
          }}
        >
          <ChanceGame pack={GUESS_PACK} isLegacyPack={false} isToday={true} />
        </div>
      );
    }

    await act(async () => {
      root!.render(<FirstFrameProbe />);
    });
    await flushUi();

    expect(effectRanAtCommit).toBe(false);
    expect(capturedTextBeforeEffects).toContain("Your name on the board (optional)");
    expect(capturedTextBeforeEffects).toContain("take turns");
    expect(capturedTextBeforeEffects).not.toMatch(/phone/i);
  });
});
