import { minimalDom } from "../helpers/minimalDom";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

const mockTrackEvent = jest.fn();

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: (...args: unknown[]) => mockTrackEvent(...args),
}));

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({
    href,
    children,
    onClick,
    ...rest
  }: {
    href: string;
    children: React.ReactNode;
    onClick?: React.MouseEventHandler<HTMLAnchorElement>;
  }) => (
    <a href={href} onClick={onClick} {...rest}>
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

import SignInGate from "@/app/guess/SignInGate";
import { KNOWN_EVENT_NAMES, sanitizeEvent } from "@/lib/analytics/sanitize";
import type { AnalyticsEventName } from "@/lib/analytics/types";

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

function findByTestId(node: DomNode, testId: string): DomNode | null {
  if (node["data-testid"] === testId) return node;
  for (const child of node.childNodes ?? []) {
    const found = findByTestId(child, testId);
    if (found) return found;
  }
  return null;
}

async function flush(): Promise<void> {
  await act(async () => {
    await Promise.resolve();
    await new Promise((r) => setTimeout(r, 0));
  });
}

function makeAuth(over: Partial<MockAuth> = {}): MockAuth {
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

describe("SignInGate analytics (#14984 follow-up)", () => {
  let host: DomNode;
  let root: Root | null = null;

  beforeEach(() => {
    mockTrackEvent.mockClear();
    mockAuth = null;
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

  it("drops the retired guess_start_more_ways_open event name and permits daily gate events", () => {
    expect(KNOWN_EVENT_NAMES.has("guess_start_more_ways_open" as AnalyticsEventName)).toBe(false);
    expect(KNOWN_EVENT_NAMES.has("guess_sign_in_gate_shown")).toBe(true);
    expect(KNOWN_EVENT_NAMES.has("guess_sign_in_gate_tap")).toBe(true);
    expect(sanitizeEvent("guess_sign_in_gate_shown", { game: "daily" })).toEqual({
      name: "guess_sign_in_gate_shown",
      params: { game: "daily" },
    });
    expect(sanitizeEvent("guess_sign_in_gate_tap", { game: "daily", action: "apple" })).toEqual({
      name: "guess_sign_in_gate_tap",
      params: { game: "daily", action: "apple" },
    });
  });

  it("renders Rodeo and Showdown directly without firing gate-shown or tap events (#15369 748: A)", async () => {
    mockAuth = makeAuth({ isLoading: true });
    await act(async () => {
      root = createRoot(host as unknown as Element);
      root.render(
        <SignInGate game="rodeo">
          <div data-testid="child">Game</div>
        </SignInGate>,
      );
    });
    await flush();
    expect(findByTestId(host, "child")).not.toBeNull();
    expect(mockTrackEvent).toHaveBeenCalledTimes(0);

    mockAuth = makeAuth({ isLoading: false, isAuthenticated: false });
    await act(async () => {
      root?.render(
        <SignInGate game="rodeo">
          <div data-testid="child">Game</div>
        </SignInGate>,
      );
    });
    await flush();
    expect(findByTestId(host, "child")).not.toBeNull();
    expect(findByTestId(host, "guess-gate-ask")).toBeNull();
    expect(mockTrackEvent).toHaveBeenCalledTimes(0);

    await act(async () => {
      root?.render(
        <SignInGate game="showdown">
          <div data-testid="child">Showdown Game</div>
        </SignInGate>,
      );
    });
    await flush();
    expect(findByTestId(host, "child")).not.toBeNull();
    expect(mockTrackEvent).toHaveBeenCalledTimes(0);
  });
});
