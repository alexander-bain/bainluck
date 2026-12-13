/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("next/navigation", () => ({ useRouter: () => ({ push: jest.fn() }) }));
jest.mock("@/lib/analytics", () => ({ trackEvent: jest.fn() }));
jest.mock("@/lib/firebase", () => ({ preloadFirebaseAuth: jest.fn() }));

const recordDiscoverInteraction = jest.fn();
const sendDiscoverInteraction = jest.fn();

jest.mock("@/lib/discoverInteractions", () => ({
  ...jest.requireActual("@/lib/discoverInteractions"),
  recordDiscoverInteraction: (...a: unknown[]) => recordDiscoverInteraction(...a),
  sendDiscoverInteraction: (...a: unknown[]) => sendDiscoverInteraction(...a),
}));

import { BundleActionBar } from "@/components/discover/BundleActionBar";
import SignInToPersonalizeInvite from "@/components/discover/SignInToPersonalizeInvite";
import {
  DiscoverFeedbackAttemptContext,
  decideDiscoverDismissAttempt,
  decideDiscoverFeedbackAttempt,
  type DiscoverFeedbackKind,
} from "@/lib/discoverFeedbackGate";
import type { FeedItem } from "@/lib/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function makeFuturesItem(id: number, name: string): FeedItem {
  return {
    type: "futures",
    score: 80,
    data: {
      id,
      name,
      category: "politics",
      top_outcomes: [
        { name: "Yes", probability: 0.62 },
        { name: "No", probability: 0.38 },
      ],
    },
  } as unknown as FeedItem;
}

describe("Decision 612 / Call 133 — signed-out Discover Like invites + dismiss hides for visit with invite once", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    localStorage.clear();
    recordDiscoverInteraction.mockClear();
    sendDiscoverInteraction.mockClear();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host.remove();
  });

  it("signed-out Like opens SignInToPersonalizeInvite and stores nothing; dismiss hides in-memory for this visit and invites once per visit", async () => {
    const items = [makeFuturesItem(101, "Market A"), makeFuturesItem(102, "Market B")];

    function Harness() {
      const [inviteOpen, setInviteOpen] = React.useState(false);
      const dismissInviteOfferedRef = React.useRef(false);
      const [sessionDismissed, setSessionDismissed] = React.useState<Set<string>>(() => new Set());

      const onFeedbackAttempt = React.useCallback((kind: DiscoverFeedbackKind = "like") => {
        if (kind === "dismiss") {
          const decision = decideDiscoverDismissAttempt("invite", dismissInviteOfferedRef.current);
          if (decision.invite) {
            dismissInviteOfferedRef.current = true;
            setInviteOpen(true);
          }
          return decision.proceedFeedback;
        }
        const decision = decideDiscoverFeedbackAttempt("invite");
        if (decision.invite) setInviteOpen(true);
        return decision.proceed;
      }, []);

      const visible = items.filter((it) => !sessionDismissed.has(String((it.data as { id: number }).id)));

      return (
        <DiscoverFeedbackAttemptContext.Provider value={onFeedbackAttempt}>
          <SignInToPersonalizeInvite
            open={inviteOpen}
            onClose={() => setInviteOpen(false)}
            onSignInGoogle={async () => {}}
            onSignInApple={async () => {}}
          />
          {visible.map((it, idx) => {
            const id = String((it.data as { id: number }).id);
            return (
              <div key={id} data-testid={`bundle-${id}`}>
                <BundleActionBar
                  items={[it]}
                  title={(it.data as { name: string }).name}
                  setId={`set-${id}`}
                  positionIndex={idx}
                  onDismiss={() => setSessionDismissed((prev) => new Set([...prev, id]))}
                />
              </div>
            );
          })}
        </DiscoverFeedbackAttemptContext.Provider>
      );
    }

    await act(async () => {
      root?.render(<Harness />);
    });

    // 1. Like on card 101 -> opens SignInToPersonalizeInvite, stores nothing, card stays visible
    const likeButtons = [...host.querySelectorAll("button")].filter((b) => b.textContent?.trim() === "Like");
    expect(likeButtons.length).toBe(2);
    await act(async () => {
      (likeButtons[0] as HTMLButtonElement).click();
    });
    expect(host.querySelector('[data-testid="discover-sign-in-invite"]')).not.toBeNull();
    expect(recordDiscoverInteraction).not.toHaveBeenCalled();
    expect(sendDiscoverInteraction).not.toHaveBeenCalled();
    expect(localStorage.length).toBe(0);
    expect(host.querySelector('[data-testid="bundle-101"]')).not.toBeNull();

    // Close invite via unified #14536 "Not now · keep in this browser" button
    const notNowBtn = [...host.querySelectorAll("button")].find(
      (b) => b.textContent?.trim() === "Not now · keep in this browser",
    );
    await act(async () => {
      notNowBtn?.click();
    });
    expect(host.querySelector('[data-testid="discover-sign-in-invite"]')).toBeNull();

    // 2. First dismiss on card 101 -> hides card 101 for this visit and opens invite once
    const firstDismissBtn = host.querySelector('[data-testid="bundle-101"] [data-testid="action-bar-dismiss"]') as HTMLButtonElement;
    await act(async () => {
      firstDismissBtn.click();
    });
    expect(host.querySelector('[data-testid="bundle-101"]')).toBeNull();
    expect(host.querySelector('[data-testid="discover-sign-in-invite"]')).not.toBeNull();
    expect(localStorage.getItem("discover_interaction_profile_v1")).toBeNull();
    expect(localStorage.getItem("discover_has_swiped")).toBeNull();
    expect(recordDiscoverInteraction).not.toHaveBeenCalled();
    expect(sendDiscoverInteraction).not.toHaveBeenCalled();

    // Close invite via unified #14536 "Not now · keep in this browser" button
    const notNow2 = [...host.querySelectorAll("button")].find(
      (b) => b.textContent?.trim() === "Not now · keep in this browser",
    );
    await act(async () => {
      notNow2?.click();
    });
    expect(host.querySelector('[data-testid="discover-sign-in-invite"]')).toBeNull();

    // 3. Second dismiss on card 102 -> hides card 102 without re-opening the invite
    const secondDismissBtn = host.querySelector('[data-testid="bundle-102"] [data-testid="action-bar-dismiss"]') as HTMLButtonElement;
    await act(async () => {
      secondDismissBtn.click();
    });
    expect(host.querySelector('[data-testid="bundle-102"]')).toBeNull();
    expect(host.querySelector('[data-testid="discover-sign-in-invite"]')).toBeNull();
    expect(localStorage.getItem("discover_interaction_profile_v1")).toBeNull();
    expect(localStorage.getItem("discover_has_swiped")).toBeNull();
  });
});
