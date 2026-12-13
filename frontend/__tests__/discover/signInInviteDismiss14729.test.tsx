/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/lib/firebase", () => ({
  preloadFirebaseAuth: jest.fn(),
}));

import SignInToPersonalizeInvite from "@/components/discover/SignInToPersonalizeInvite";
import { isMomentDismissed } from "@/lib/accountPitchMoments";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

describe("#14729 row 5 — SignInToPersonalizeInvite records dismissal on every close path", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    localStorage.clear();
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

  it("tapping the backdrop calls dismissMoment('discover_like') as well as onClose", async () => {
    const onClose = jest.fn();
    await act(async () => {
      root?.render(
        <SignInToPersonalizeInvite
          open
          onClose={onClose}
          onSignInGoogle={async () => {}}
          onSignInApple={async () => {}}
        />,
      );
    });
    expect(isMomentDismissed("discover_like")).toBe(false);

    const overlay = host.querySelector('[data-testid="discover-sign-in-invite"]') as HTMLElement;
    expect(overlay).not.toBeNull();
    await act(async () => {
      overlay.click();
    });

    expect(onClose).toHaveBeenCalledTimes(1);
    expect(isMomentDismissed("discover_like")).toBe(true);
  });

  it("pressing Escape calls dismissMoment('discover_like') as well as onClose", async () => {
    const onClose = jest.fn();
    await act(async () => {
      root?.render(
        <SignInToPersonalizeInvite
          open
          onClose={onClose}
          onSignInGoogle={async () => {}}
          onSignInApple={async () => {}}
        />,
      );
    });
    expect(isMomentDismissed("discover_like")).toBe(false);

    await act(async () => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    });

    expect(onClose).toHaveBeenCalledTimes(1);
    expect(isMomentDismissed("discover_like")).toBe(true);
  });
});
