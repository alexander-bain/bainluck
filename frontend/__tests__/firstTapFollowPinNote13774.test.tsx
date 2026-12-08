import fs from "node:fs";
import path from "node:path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { FirstTapActionNote } from "@/components/FirstTapActionNote";
import { PinButton } from "@/components/PinButton";
import {
  claimFirstTapNote,
  FIRST_FOLLOW_NOTE,
  FIRST_PIN_NOTE,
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
  const originalWindow = globalThis.window;

  beforeEach(() => {
    const storage = createMemoryStorage();
    Object.defineProperty(globalThis, "window", {
      configurable: true,
      writable: true,
      value: { localStorage: storage },
    });
  });

  afterEach(() => {
    if (originalWindow === undefined) {
      // @ts-expect-error test cleanup when node env lacks window
      delete globalThis.window;
    } else {
      Object.defineProperty(globalThis, "window", {
        configurable: true,
        writable: true,
        value: originalWindow,
      });
    }
  });

  test("copy matches Decision 712: A word for word with no long dash", () => {
    expect(FIRST_FOLLOW_NOTE).toBe("Following: more like this in Discover.");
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

  test("floating note uses ordinary primary ink, zero layout shift, and no dialog or dismiss button", () => {
    for (const [kind, text] of [
      ["follow", FIRST_FOLLOW_NOTE],
      ["pin", FIRST_PIN_NOTE],
    ] as const) {
      const html = renderToStaticMarkup(
        <FirstTapActionNote kind={kind} visible fading={false} />,
      );
      expect(html).toContain(text);
      expect(html).toContain(`data-testid="first-tap-note-${kind}"`);
      expect(html).toContain("text-text-primary");
      expect(html).not.toContain("text-text-muted");
      expect(html).not.toContain("text-text-secondary");
      expect(html).toContain("absolute");
      expect(html).toContain("pointer-events-none");
      expect(html).not.toContain('role="dialog"');
      expect(html).not.toContain("<button");
    }

    expect(
      renderToStaticMarkup(<FirstTapActionNote kind="pin" visible={false} />),
    ).toBe("");

    const unclickedPinHtml = renderToStaticMarkup(
      <PinButton pinned={false} onToggle={() => {}} variant="labelled" />,
    );
    expect(unclickedPinHtml).not.toContain(FIRST_PIN_NOTE);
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
      expect(src).toContain('<FirstTapActionNote');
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
