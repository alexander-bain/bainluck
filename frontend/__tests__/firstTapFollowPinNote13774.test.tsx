/** @jest-environment jsdom */
import fs from "node:fs";
import path from "node:path";
import React, { act } from "react";
import { createRoot } from "react-dom/client";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const mockAuthState = {
  user: null as { uid: string } | null,
  isAuthenticated: false,
  isLoading: false,
  isAuthAvailable: true,
  signInWithGoogle: async () => null,
  signInWithApple: async () => null,
  signOut: async () => {},
};

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => mockAuthState,
}));

import { FirstTapActionNote, useFirstTapNote } from "@/components/FirstTapActionNote";
import { PinButton } from "@/components/PinButton";
import {
  claimFirstTapNote,
  FIRST_FOLLOW_NOTE,
  FIRST_PIN_NOTE,
  FIRST_TAP_FADE_MS,
  FIRST_TAP_HIDE_MS,
  firstTapStorageKey,
  hasSeenFirstTapNote,
} from "@/lib/firstTapNote13774";

const FRONTEND_ROOT = path.resolve(__dirname, "..");

function createMemoryStorage(): Storage {
  const store = new Map<string, string>();
  return {
    get length() {
      return store.size;
    },
    clear() {
      store.clear();
    },
    getItem(key: string) {
      return store.has(key) ? store.get(key)! : null;
    },
    key(index: number) {
      return Array.from(store.keys())[index] ?? null;
    },
    removeItem(key: string) {
      store.delete(key);
    },
    setItem(key: string, value: string) {
      store.set(key, String(value));
    },
  };
}

describe("#13774 — first-tap Follow and Pin explanation notes", () => {
  const originalLocalStorage = window.localStorage;

  beforeEach(() => {
    mockAuthState.user = null;
    mockAuthState.isAuthenticated = false;
    mockAuthState.isLoading = false;
    const storage = createMemoryStorage();
    Object.defineProperty(window, "localStorage", {
      configurable: true,
      writable: true,
      value: storage,
    });
  });

  afterEach(() => {
    Object.defineProperty(window, "localStorage", {
      configurable: true,
      writable: true,
      value: originalLocalStorage,
    });
  });

  test("copy matches Decision 720: A / Call 243 (Follow) and Decision 712: A (Pin) with no long dash", () => {
    expect(FIRST_FOLLOW_NOTE).toBe("Following: always in My Stuff from now on.");
    expect(FIRST_PIN_NOTE).toBe("Pinned: it stays at the top of My Stuff.");
    for (const copy of [FIRST_FOLLOW_NOTE, FIRST_PIN_NOTE]) {
      expect(copy).not.toContain("\u2014");
      expect(copy).not.toContain("\u2013");
    }
  });

  test("signed-out device shows each note once and never again", () => {
    expect(hasSeenFirstTapNote("follow")).toBe(false);
    expect(hasSeenFirstTapNote("pin")).toBe(false);

    expect(claimFirstTapNote("follow")).toBe(true);
    expect(hasSeenFirstTapNote("follow")).toBe(true);
    expect(claimFirstTapNote("follow")).toBe(false);
    expect(claimFirstTapNote("follow")).toBe(false);

    // Pin remains independent from Follow on the same device
    expect(hasSeenFirstTapNote("pin")).toBe(false);
    expect(claimFirstTapNote("pin")).toBe(true);
    expect(hasSeenFirstTapNote("pin")).toBe(true);
    expect(claimFirstTapNote("pin")).toBe(false);
  });

  test("signed-in viewers have independent per-person show-once state", () => {
    expect(firstTapStorageKey("pin", null)).not.toBe(
      firstTapStorageKey("pin", "user-123"),
    );

    expect(claimFirstTapNote("pin", "user-123")).toBe(true);
    expect(claimFirstTapNote("pin", "user-123")).toBe(false);

    // Different signed-in user or signed-out device still gets its own first tap
    expect(claimFirstTapNote("pin", "user-456")).toBe(true);
    expect(claimFirstTapNote("pin", "user-456")).toBe(false);
    expect(claimFirstTapNote("pin", null)).toBe(true);
    expect(claimFirstTapNote("pin", null)).toBe(false);
  });

  test("floating note uses text-xs with wrapping, 5s fade, ordinary primary ink, zero layout shift, and no dialog or dismiss button", async () => {
    expect(FIRST_TAP_FADE_MS).toBe(5000);
    expect(FIRST_TAP_HIDE_MS).toBeGreaterThan(FIRST_TAP_FADE_MS);

    const renderNoteBodyHtml = async (element: React.ReactElement): Promise<string> => {
      const host = document.createElement("div");
      document.body.appendChild(host);
      const root = createRoot(host);
      try {
        await act(async () => {
          root.render(element);
        });
        return document.body.innerHTML;
      } finally {
        await act(async () => {
          root.unmount();
        });
        host.remove();
      }
    };

    for (const [kind, text] of [
      ["follow", FIRST_FOLLOW_NOTE],
      ["pin", FIRST_PIN_NOTE],
    ] as const) {
      const html = await renderNoteBodyHtml(
        <FirstTapActionNote kind={kind} visible fading={false} />,
      );
      expect(html).toContain(text);
      expect(html).toContain(`data-testid="first-tap-note-${kind}"`);
      expect(html).toContain("text-xs");
      expect(html).not.toContain("text-[11px]");
      expect(html).toContain("whitespace-normal");
      expect(html).not.toContain("whitespace-nowrap");
      expect(html).toContain("text-text-primary");
      expect(html).not.toContain("text-text-muted");
      expect(html).not.toContain("text-text-secondary");
      expect(html).toContain("absolute");
      expect(html).toContain("pointer-events-none");
      expect(html).not.toContain('role="dialog"');
      expect(html).not.toContain("<button");
    }

    const hiddenHtml = await renderNoteBodyHtml(
      <FirstTapActionNote kind="pin" visible={false} />,
    );
    expect(hiddenHtml).not.toContain(`data-testid="first-tap-note-pin"`);

    const unclickedHtml = await renderNoteBodyHtml(
      <PinButton pinned={false} onToggle={() => {}} variant="labelled" />,
    );
    expect(unclickedHtml).not.toContain(FIRST_PIN_NOTE);
  });

  test("signed-out first pin marks seen without showing floating note while #14536 sheet owns it", async () => {
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);

    function Harness() {
      const pinNote = useFirstTapNote("pin");
      return (
        <button type="button" onClick={() => pinNote.trigger()}>
          {pinNote.visible ? "SHOWN" : "HIDDEN"}
        </button>
      );
    }

    try {
      await act(async () => {
        root.render(<Harness />);
      });
      const btn = container.querySelector("button")!;
      expect(btn.textContent).toBe("HIDDEN");
      await act(async () => {
        btn.click();
      });
      expect(hasSeenFirstTapNote("pin", null)).toBe(true);
      expect(btn.textContent).toBe("HIDDEN");

      // Signed-in user tapping Pin for the first time sees the floating note
      mockAuthState.user = { uid: "signed-in-user" };
      mockAuthState.isAuthenticated = true;
      await act(async () => {
        root.render(<Harness />);
      });
      await act(async () => {
        btn.click();
      });
      expect(hasSeenFirstTapNote("pin", "signed-in-user")).toBe(true);
      expect(btn.textContent).toBe("SHOWN");
    } finally {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    }
  });

  test("every website Pin and Follow surface wires the note and leaves GA4 hooks intact", () => {
    const pinFiles = [
      "components/PinButton.tsx",
      "components/EventCard183A.tsx",
      "components/event/EventPageHeadline199.tsx",
      "components/FuturesCard.tsx",
      "components/EventCard.tsx",
      "components/event/SharedEventLanding1D.tsx",
    ];
    for (const rel of pinFiles) {
      const src = fs.readFileSync(path.join(FRONTEND_ROOT, rel), "utf8");
      expect(src).toContain('useFirstTapNote("pin")');
      expect(src).toContain("<FirstTapActionNote");
      expect(src).toContain('kind="pin"');
    }

    const onboardingSrc = fs.readFileSync(
      path.join(FRONTEND_ROOT, "app/onboarding/page.tsx"),
      "utf8",
    );
    expect(onboardingSrc).toContain('useFirstTapNote("follow")');
    expect(onboardingSrc).toContain('kind="follow"');
    expect(onboardingSrc).toContain("usePageTracking(");
    expect(onboardingSrc).toContain("useScrollDepth(");
    expect(onboardingSrc).toContain("useEngagementTime(");
  });
});
