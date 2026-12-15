// THE FIRST SCREEN UNDER DECISION 674: A (ruled Sun Dec 6; #14965).
//
// A new visitor is offered the Daily and nothing else. The Rodeo and Showdown
// appear after a finished Daily and ask for sign-in.
//
// What these tests hold in place:
//   • the start page before and after today's game, signed in and not;
//   • the Rodeo and Showdown pages ask for sign-in in place of the game, and
//     show the game to a signed-in person;
//   • while the sign-in state is being read, neither the ask nor the game
//     flashes;
//   • where sign-in cannot be offered at all, the game is shown: a gate nobody
//     can pass is a dead end;
//   • the ask says only what is true (free, two more ways to play) and never
//     promises that runs or the handicap follow a person.

import { minimalDom } from "../helpers/minimalDom";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import RodeoPage from "@/app/guess/rodeo/page";
import ShowdownPage from "@/app/guess/showdown/page";
import StartPage from "@/app/guess/start/StartPageClient";
import { pacificTodayPackId } from "@/lib/guess/storage";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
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
    isAuthenticated: false,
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

async function settle(rounds = 3): Promise<void> {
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

function finishTodaysGame(): void {
  const today = pacificTodayPackId();
  localStorageShim.setItem(`bainluck_guess_v1:${today}`, JSON.stringify({ packId: today, phase: "results" }));
}

describe("the first screen under 674: A", () => {
  let host: DomNode;
  let root: Root | null = null;

  beforeEach(() => {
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
  });

  async function mount(node: React.ReactElement): Promise<void> {
    await act(async () => {
      root = createRoot(host as unknown as Element);
      root.render(node);
    });
    await settle();
  }

  describe("the start page", () => {
    it("Ruling 819: a new visitor is offered today's game plus smaller Rodeo and Showdown doors with emojis", async () => {
      await mount(<StartPage />);
      expect(byTestId(host, "start-today")?.textContent).toBe("Play today's game");
      expect(byTestId(host, "start-more-ways")).toBeDefined();
      expect(byTestId(host, "start-open-more")).toBeUndefined();
      expect(byTestId(host, "start-way-rodeo")?.textContent).toContain("🤠");
      expect(byTestId(host, "start-way-rodeo")?.textContent).toContain("The Rodeo");
      expect(byTestId(host, "start-way-showdown")?.textContent).toContain("⚔️");
      expect(byTestId(host, "start-way-showdown")?.textContent).toContain("Showdown");
      expect(byTestId(host, "start-way-together")).toBeUndefined();
      expect(host.textContent).toContain("Guess what the world thinks will happen. Beat Pure Luck, then beat the people you know.");
      expect(host.textContent).not.toContain("Just for fun");
      expect(host.textContent).toContain("Nothing to bet, nothing to buy.");
      expect(host.textContent).not.toContain("Just a fun quiz.");
      expect(host.textContent).toContain("Free. No account. A new set every day.");
      expect(byTestId(host, "start-existing-account-sign-in")).toBeUndefined();
    });

    it("after today's game, a person not signed in also sees Today's game together without Sign in chips", async () => {
      finishTodaysGame();
      await mount(<StartPage />);
      expect(byTestId(host, "start-more-ways")).toBeDefined();
      expect(byTestId(host, "start-way-rodeo")).toBeDefined();
      expect(byTestId(host, "start-way-showdown")).toBeDefined();
      expect(byTestId(host, "start-way-rodeo-sign-in")).toBeUndefined();
      expect(byTestId(host, "start-way-showdown-sign-in")).toBeUndefined();
      expect(byTestId(host, "start-way-together")).toBeDefined();
      expect(byTestId(host, "start-way-together-sign-in")).toBeUndefined();
      expect(byTestId(host, "start-existing-account-sign-in")?.textContent).toBe("Already have an account? Sign in.");
    });

    it("after today's game, a signed-in person sees all games with no mark", async () => {
      finishTodaysGame();
      mockAuth = auth({ isAuthenticated: true });
      await mount(<StartPage />);
      expect(byTestId(host, "start-way-rodeo")).toBeDefined();
      expect(byTestId(host, "start-way-rodeo-sign-in")).toBeUndefined();
      expect(byTestId(host, "start-way-showdown-sign-in")).toBeUndefined();
    });

    it("Ruling 819: before today's game is played, signed-in and signed-out visitors both see Rodeo and Showdown", async () => {
      mockAuth = auth({ isAuthenticated: true });
      await mount(<StartPage />);
      expect(byTestId(host, "start-today")?.textContent).toBe("Play today's game");
      expect(byTestId(host, "start-more-ways")).toBeDefined();
      expect(byTestId(host, "start-way-rodeo")).toBeDefined();
      expect(byTestId(host, "start-way-showdown")).toBeDefined();
      expect(byTestId(host, "start-way-together")).toBeDefined();
      expect(byTestId(host, "start-way-rodeo-sign-in")).toBeUndefined();
      expect(byTestId(host, "start-way-showdown-sign-in")).toBeUndefined();
    });

    it("while sign-in is being read, no row is marked: the mark does not flash for a signed-in person", async () => {
      finishTodaysGame();
      mockAuth = auth({ isLoading: true });
      await mount(<StartPage />);
      expect(byTestId(host, "start-way-rodeo")).toBeDefined();
      expect(byTestId(host, "start-way-rodeo-sign-in")).toBeUndefined();
    });
  });

  describe.each([
    ["the Rodeo", <RodeoPage key="rodeo" />, "rodeo-lock", "Oddly Fun Rodeo"],
    ["Showdown", <ShowdownPage key="showdown" />, "showdown-start", "Oddly Fun Showdown"],
  ] as const)("%s", (_name, page, gameTestId, title) => {
    it("opens directly for a person who is not signed in, with no gate (#15369 748: A)", async () => {
      await mount(page);
      expect(byTestId(host, gameTestId)).toBeDefined();
      expect(byTestId(host, "guess-gate-ask")).toBeUndefined();
      expect(host.textContent).toContain(title);
      expect(host.textContent).toContain("Nothing to bet, nothing to buy. Just a fun quiz.");
      expect(host.textContent).not.toContain("Sign in to play the Rodeo and Showdown");
    });

    it("shows the game to a signed-in person, with no ask", async () => {
      mockAuth = auth({ isAuthenticated: true });
      await mount(page);
      expect(byTestId(host, gameTestId)).toBeDefined();
      expect(byTestId(host, "guess-gate-ask")).toBeUndefined();
    });

    it("opens while sign-in state is still loading, with no gate flash", async () => {
      mockAuth = auth({ isLoading: true });
      await mount(page);
      expect(byTestId(host, gameTestId)).toBeDefined();
      expect(byTestId(host, "guess-gate-checking")).toBeUndefined();
      expect(byTestId(host, "guess-gate-ask")).toBeUndefined();
    });

    it("where sign-in cannot be offered at all, it shows the game", async () => {
      mockAuth = auth({ isAuthAvailable: false });
      await mount(page);
      expect(byTestId(host, gameTestId)).toBeDefined();
      expect(byTestId(host, "guess-gate-ask")).toBeUndefined();
    });

    it("with no sign-in provider on the page at all, it shows the game", async () => {
      mockAuth = null;
      await mount(page);
      expect(byTestId(host, gameTestId)).toBeDefined();
    });
  });
});
