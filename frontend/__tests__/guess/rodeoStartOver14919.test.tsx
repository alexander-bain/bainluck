// /guess/rodeo (#14919) — STARTING OVER WHILE AN ANSWER IS SHOWING.
//
// The installed review found it on #14920: lock a card, then tap "Start my
// handicap over" while its answer is still on screen. The plays were cleared
// but the page stayed in its reveal, with no play left to read the miss from,
// and printed "Off by null." This mounts the real page and taps the two
// buttons, because the fault lived between two pieces of state and no pure
// function could show it.

import { minimalDom } from "../helpers/minimalDom";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import RodeoPage from "@/app/guess/rodeo/page";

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

describe("the Rodeo: starting over while an answer is showing", () => {
  let host: DomNode;
  let root: Root | null = null;

  beforeEach(async () => {
    localStorageShim.clear();
    host = minimalDoc.createElement("div");
    minimalDoc.body.appendChild(host);
    await act(async () => {
      root = createRoot(host as unknown as Element);
      root.render(<RodeoPage />);
    });
    await settle();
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

  it("opens on a card to guess, with nothing to start over yet", () => {
    expect(byTestId(host, "rodeo-lock")).toBeDefined();
    expect(byTestId(host, "rodeo-verdict")).toBeUndefined();
    expect(byTestId(host, "rodeo-start-over")).toBeUndefined();
  });

  it("locking a card shows its verdict and offers to start over", async () => {
    await tap(host, "rodeo-lock");
    expect(byTestId(host, "rodeo-verdict")?.textContent).toMatch(/^(Safe\. )?Off by \d+ points?\./);
    expect(byTestId(host, "rodeo-start-over")).toBeDefined();
    expect(byTestId(host, "rodeo-lock")).toBeUndefined();
  });

  it("starting over during that reveal deals a new card to guess and never prints a verdict with no play behind it", async () => {
    const firstCard = byTestId(host, "rodeo-card")?.textContent ?? "";
    await tap(host, "rodeo-lock");
    await tap(host, "rodeo-start-over");

    // No verdict, no track, and no "null" anywhere a person can read.
    expect(byTestId(host, "rodeo-verdict")).toBeUndefined();
    expect(byTestId(host, "rodeo-track")).toBeUndefined();
    expect(host.textContent).not.toMatch(/null|undefined|NaN/);

    // Back to a card to guess, at the middle, and not the card just seen.
    expect(byTestId(host, "rodeo-lock")).toBeDefined();
    expect(byTestId(host, "rodeo-guess")?.textContent).toBe("50%");
    expect(byTestId(host, "rodeo-card")?.textContent).not.toBe(firstCard);

    // Everything counted is back to nothing, on the page and on the device.
    expect(byTestId(host, "rodeo-run")?.textContent).toBe("0");
    expect(byTestId(host, "rodeo-best")?.textContent).toBe("0");
    expect(byTestId(host, "rodeo-handicap")?.textContent).toBe("none");
    expect(byTestId(host, "rodeo-start-over")).toBeUndefined();
    expect(store.size).toBe(0);
  });

  it("the game goes on after starting over: the next lock counts as the first card", async () => {
    await tap(host, "rodeo-lock");
    await tap(host, "rodeo-start-over");
    await tap(host, "rodeo-lock");
    expect(byTestId(host, "rodeo-verdict")?.textContent).toMatch(/Off by \d+ points?\./);
    expect(host.textContent).toContain("Average miss over your last card");
    expect(host.textContent).not.toMatch(/null|undefined|NaN/);
  });
});
