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

  it("drops the retired guess_start_more_ways_open event name", () => {
    expect(KNOWN_EVENT_NAMES.has("guess_start_more_ways_open" as AnalyticsEventName)).toBe(false);
    expect(KNOWN_EVENT_NAMES.has("guess_sign_in_gate_shown")).toBe(true);
    expect(KNOWN_EVENT_NAMES.has("guess_sign_in_gate_tap")).toBe(true);
  });

  it("fires shown only when ask state renders, and fires tap for apple, google, and daily", async () => {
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

    // Re-rendering while already in ask state must not duplicate the shown event.
    await act(async () => {
      root?.render(
        <SignInGate game="rodeo">
          <div data-testid="child">Game</div>
        </SignInGate>,
      );
    });
    await flush();

    expect(mockTrackEvent).toHaveBeenCalledTimes(1);
    expect(mockTrackEvent).toHaveBeenCalledWith("guess_sign_in_gate_shown", { game: "rodeo" });

    const tap = async (testId: string) => {
      const node = findByTestId(host, testId);
      expect(node).not.toBeNull();
      const propKey = Object.keys(node as DomNode).find((k) => k.startsWith("__reactProps$"));
      const onClick = propKey ? ((node as DomNode)[propKey] as { onClick?: () => void }).onClick : undefined;
      expect(typeof onClick).toBe("function");
      await act(async () => {
        onClick?.();
      });
    };

    await tap("guess-gate-apple");
    await tap("guess-gate-google");
    await tap("guess-gate-daily");
    await flush();

    expect(mockTrackEvent.mock.calls).toEqual([
      ["guess_sign_in_gate_shown", { game: "rodeo" }],
      ["guess_sign_in_gate_tap", { game: "rodeo", action: "apple" }],
      ["guess_sign_in_gate_tap", { game: "rodeo", action: "google" }],
      ["guess_sign_in_gate_tap", { game: "rodeo", action: "daily" }],
    ]);

    for (const [evName, rawParams] of mockTrackEvent.mock.calls) {
      const clean = sanitizeEvent(evName as AnalyticsEventName, rawParams as Record<string, unknown>);
      expect(clean).not.toBeNull();
      expect(clean?.params).toEqual(rawParams);
    }
  });

  it("attributes showdown gate events to game=showdown and omits events when gate stands open", async () => {
    mockAuth = makeAuth({ isAuthenticated: true });
    await act(async () => {
      root = createRoot(host as unknown as Element);
      root.render(
        <SignInGate game="showdown">
          <div data-testid="child">Game</div>
        </SignInGate>,
      );
    });
    await flush();
    expect(mockTrackEvent).toHaveBeenCalledTimes(0);

    mockAuth = makeAuth({ isAuthenticated: false });
    await act(async () => {
      root?.render(
        <SignInGate game="showdown">
          <div data-testid="child">Game</div>
        </SignInGate>,
      );
    });
    await flush();
    expect(mockTrackEvent.mock.calls).toEqual([["guess_sign_in_gate_shown", { game: "showdown" }]]);
  });
});
