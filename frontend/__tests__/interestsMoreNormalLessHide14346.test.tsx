/**
 * #14346 (Decision 548: A) — Your Interests: More · Normal · Less · Hide.
 */

import { minimalDom } from "./helpers/minimalDom";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
import { mergeInterests } from "@/lib/categoryInterests";
import {
  INTEREST_LEVELS,
  getInterestLabel,
  getLevelLabel,
  isChosenLevel,
  stepDown,
  stepUp,
} from "@/hooks/useCategoryInterests";
import EndOfFeedCard from "@/components/discover/EndOfFeedCard";

describe("#14346 More / Normal / Less / Hide contracts", () => {
  it("exposes the four-tier scale and steps safely without auto-hiding", () => {
    expect(INTEREST_LEVELS).toEqual([-1.0, 0.1, 0.3, 1.0]);
    expect(getLevelLabel(1.0)).toBe("More");
    expect(getLevelLabel(0.3)).toBe("Normal");
    expect(getLevelLabel(0.1)).toBe("Less");
    expect(getLevelLabel(0)).toBe("Less");
    expect(getLevelLabel(-1.0)).toBe("Hide");
    expect(getInterestLabel(undefined)).toBe("Not set");

    expect(stepUp(-1.0)).toBe(0.1);
    expect(stepUp(0)).toBe(0.3);
    expect(stepUp(0.1)).toBe(0.3);
    expect(stepUp(0.3)).toBe(1.0);
    expect(stepDown(1.0)).toBe(0.3);
    expect(stepDown(0.3)).toBe(0.1);
    // Thumbs down never auto-hides to -1.0
    expect(stepDown(0.1)).toBe(0.1);
    expect(stepDown(0)).toBe(0.1);

    expect(isChosenLevel(0, 0.1)).toBe(true);
    expect(isChosenLevel(0, -1.0)).toBe(false);
    expect(isChosenLevel(-1.0, -1.0)).toBe(true);
  });

  it("mergeInterests preserves explicit Hide (-1.0) when the other map lacks the key", () => {
    expect(mergeInterests({ baseball: -1.0 }, {})).toEqual({ baseball: -1.0 });
    expect(mergeInterests({}, { baseball: -1.0 })).toEqual({ baseball: -1.0 });
    // Max still wins when the other side set a higher preference
    expect(mergeInterests({ baseball: -1.0 }, { baseball: 0.3 })).toEqual({
      baseball: 0.3,
    });
  });

  it("EndOfFeedCard displays the hidden-sports notice with a Preferences link when present", () => {
    const html = renderToStaticMarkup(
      React.createElement(EndOfFeedCard, {
        count: 0,
        onRefresh: () => {},
        hiddenSportsNotice: "Some sports are hidden on Discover.",
      }),
    );
    expect(html).toContain("Some sports are hidden on Discover.");
    expect(html).toContain("/preferences");
    expect(html).toContain("Review Your Interests");
  });

  it("signed-out /preferences shows one plain line + Sign in button instead of controls (Call 130)", async () => {
    type DomNode = {
      tagName?: string;
      data?: string;
      nodeValue?: string;
      textContent: string;
      childNodes: DomNode[];
      [extra: string]: unknown;
    };
    const walk = (n: DomNode): DomNode[] => [n, ...n.childNodes.flatMap(walk)];
    const visibleText = (n: DomNode): string => {
      if (!n.childNodes || n.childNodes.length === 0) {
        return n.data ?? n.nodeValue ?? n.textContent ?? "";
      }
      return n.childNodes
        .map(visibleText)
        .filter((s) => s.length > 0)
        .join(" ")
        .replace(/\s+/g, " ")
        .trim();
    };

    let host!: DomNode;
    let root!: { unmount: () => void; render: (el: React.ReactElement) => void };
    let ReactLocal!: typeof React;
    jest.isolateModules(() => {
      jest.doMock("@/hooks/useCategoryInterests", () => ({
        ...jest.requireActual("@/hooks/useCategoryInterests"),
        useCategoryInterests: () => ({
          interests: {},
          setInterest: () => {},
          isLoading: false,
        }),
      }));
      jest.doMock("@/hooks", () => ({
        usePageTracking: () => {},
        useScrollDepth: () => {},
        useEngagementTime: () => {},
        usePinnedEvents: () => ({
          pinnedIds: [],
          isPinned: () => false,
          togglePin: () => {},
          isMaxReached: false,
        }),
        usePinnedFutures: () => ({
          pinnedIds: [],
          isPinned: () => false,
          togglePin: () => {},
          isMaxReached: false,
        }),
      }));
      jest.doMock("next/navigation", () => ({
        useRouter: () => ({ push: () => {}, replace: () => {}, prefetch: () => {} }),
        useParams: () => ({}),
      }));
      jest.doMock("next/link", () => ({
        __esModule: true,
        default: ({
          href,
          children,
          ...rest
        }: {
          href: string;
          children: React.ReactNode;
          [k: string]: unknown;
          // eslint-disable-next-line @typescript-eslint/no-var-requires
        }) => require("react").createElement("a", { href, ...rest }, children),
      }));
      jest.doMock("@/components/AuthProvider", () => ({
        useAuthContext: () => ({
          user: null,
          isAuthenticated: false,
          isLoading: false,
          signInWithGoogle: async () => {},
          signInWithApple: async () => {},
          signOut: async () => {},
        }),
      }));
      jest.doMock("@/lib/api", () => ({
        fetchUserPreferences: () => Promise.resolve({ favorites: [] }),
        removeFavorite: () => Promise.resolve(),
        fetchEventsByIds: () => Promise.resolve([]),
        fetchFuturesByIds: () => Promise.resolve([]),
      }));
      jest.doMock("swr", () => ({
        __esModule: true,
        default: () => ({ data: undefined, error: undefined, isLoading: false, mutate: () => {} }),
      }));
      /* eslint-disable @typescript-eslint/no-var-requires */
      ReactLocal = require("react");
      const { createRoot } = require("react-dom/client");
      const Page = require("@/app/preferences/page").default;
      /* eslint-enable @typescript-eslint/no-var-requires */
      host = (
        minimalDom.document as unknown as {
          createElement: (tag: string) => DomNode;
        }
      ).createElement("div");
      root = createRoot(host as unknown as Element);
      ReactLocal.act(() => {
        root.render(ReactLocal.createElement(Page));
      });
    });

    await ReactLocal.act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    const signedOutText = visibleText(host);
    expect(signedOutText).toContain(
      "Sign in to choose More, Less, or Hide for each sport, and to keep your teams and pins on every device.",
    );
    expect(signedOutText).not.toContain("Sign in to sync across devices");
    expect(signedOutText).not.toContain("Fine-tune each sport");
    expect(signedOutText).not.toContain("Every sport is set to Normal");
    expect(signedOutText).not.toContain("saved locally");

    const signInBtn = walk(host).find(
      (n) => n.tagName === "BUTTON" && n.textContent.trim() === "Sign in",
    );
    expect(signInBtn).toBeDefined();
    const propsKey = Object.keys(signInBtn!).find((k) => k.startsWith("__reactProps$"));
    const onClick = propsKey
      ? (signInBtn![propsKey] as { onClick?: () => void }).onClick
      : undefined;
    await ReactLocal.act(async () => {
      onClick?.();
    });

    const modalText = visibleText(host);
    // #14666 gave the sign-in sheet the one account card. Its heading is the
    // sheet's first line now; the older "Sign in to personalize Discover" no
    // longer exists anywhere in the app.
    expect(modalText).toContain("Make Bain Luck yours");
    expect(modalText).not.toContain("Sign in to personalize Discover");
    expect(modalText).toContain("Continue with Google");

    await ReactLocal.act(async () => {
      root.unmount();
    });
  });
});
