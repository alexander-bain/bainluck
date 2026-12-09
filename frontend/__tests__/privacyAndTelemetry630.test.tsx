import { readFileSync } from "fs";
import path from "path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const ANALYTICS_HOOKS = {
  usePageTracking: () => undefined,
  useScrollDepth: () => undefined,
  useEngagementTime: () => undefined,
};

function normalize(text: string): string {
  return text.replace(/\s+/g, " ").trim();
}

describe("Decision 630 & #14659 — /privacy and Preferences Privacy & analytics card", () => {
  const privacySource = readFileSync(
    path.join(process.cwd(), "app/privacy/page.tsx"),
    "utf-8",
  );
  const prefsSource = readFileSync(
    path.join(process.cwd(), "components/Analytics/TelemetryPreferences.tsx"),
    "utf-8",
  );

  it("/privacy names no venue and no hosting or infrastructure company", () => {
    const forbiddenNames = [
      /\bKalshi\b/i,
      /\bPolymarket\b/i,
      /\bVercel\b/i,
      /\bHeroku\b/i,
      /\bSentry\b/i,
      /\bCrashlytics\b/i,
      /\bPapertrail\b/i,
      /\bOpenAI\b/i,
      /\bAnthropic\b/i,
      /\bAmazon Web Services\b/i,
    ];
    for (const pattern of forbiddenNames) {
      expect(privacySource).not.toMatch(pattern);
      expect(prefsSource).not.toMatch(pattern);
    }
  });

  it("/privacy renders the approved Decision 630 headings, date, and campaign copy", () => {
    let markup = "";
    jest.isolateModules(() => {
      jest.doMock("@/hooks", () => ANALYTICS_HOOKS);
      /* eslint-disable @typescript-eslint/no-var-requires */
      const PrivacyPage = require("@/app/privacy/page").default;
      /* eslint-enable @typescript-eslint/no-var-requires */
      markup = renderToStaticMarkup(React.createElement(PrivacyPage));
    });
    const plain = normalize(markup.replace(/<[^>]+>/g, " ").replace(/\s+([.,])/g, "$1"));
    expect(plain).toMatch(/Last updated: [A-Z][a-z]+ \d{1,2}, 202\d/);
    expect(plain).not.toContain("(the day this ships)");
    expect(plain).not.toContain("May 17, 2026");
    expect(plain).toContain("The short version");
    expect(plain).toContain("If you never sign in");
    expect(plain).toContain("If you sign in");
    expect(plain).toContain("Analytics, reports and models");
    expect(plain).toContain("The rest");
    expect(plain).toContain(
      "the first day you opened Bain Luck, which steps you have already been counted for, and the campaign name from the link you first followed, if it carried one. The first two stay on your device and are never sent to us. The campaign name is sent with the anonymous counts described below; it names a link, not you.",
    );
    expect(plain).toContain(
      "a campaign name if the link you followed carried one",
    );
    expect(plain).toContain("A board entry you saved: for as long as its board exists.");
    expect(plain).toContain("Delete your account whenever you like.");
    expect(plain).toContain("It is gone within 26 hours.");
    expect(plain).toContain(
      "We send none of them anything about you. Your browser loads some pictures straight from Pexels and TMDB, as it would on any website.",
    );
    expect(plain).not.toContain(
      "Delete your account whenever you like, and everything in it goes too.",
    );
    expect(plain).not.toContain(
      "It cannot be turned back into your address, and it is gone within 26 hours.",
    );
    expect(plain).not.toContain("None of these receive anything about you.");
    expect(plain).not.toContain("Advertising identifiers");
    expect(plain).not.toContain("We do not follow you into other apps or sites.");
    expect(markup).not.toContain("text-text-muted");

    /* eslint-disable @typescript-eslint/no-var-requires */
    const { metadata: privacyMetadata } = require("@/app/privacy/layout");
    const { metadata: aboutMetadata } = require("@/app/about/layout");
    /* eslint-enable @typescript-eslint/no-var-requires */
    const homeSocialTitle = "Bain Luck — Probability, not betting.";
    const privacyDescription =
      "You can use Bain Luck without an account. We never sell information about you.";

    expect(privacyMetadata.title).toBe("Privacy");
    expect(privacyMetadata.description).toBe(privacyDescription);
    expect(privacyMetadata.alternates?.canonical).toBe("/privacy");
    expect(privacyMetadata.openGraph?.url).toBe("/privacy");
    expect(privacyMetadata.openGraph?.title).toBe("Privacy · Bain Luck");
    expect(privacyMetadata.openGraph?.description).toBe(privacyDescription);
    expect(Array.isArray(privacyMetadata.openGraph?.images)).toBe(true);
    expect((privacyMetadata.openGraph?.images as unknown[]).length).toBeGreaterThan(0);
    expect(privacyMetadata.twitter?.title).toBe("Privacy · Bain Luck");
    expect(privacyMetadata.twitter?.description).toBe(privacyDescription);
    expect(Array.isArray(privacyMetadata.twitter?.images)).toBe(true);
    expect((privacyMetadata.twitter?.images as unknown[]).length).toBeGreaterThan(0);
    expect(privacyMetadata.openGraph?.title).not.toBe(homeSocialTitle);
    expect(privacyMetadata.twitter?.title).not.toBe(homeSocialTitle);

    expect(aboutMetadata.title).toBe("About");
    expect(aboutMetadata.alternates?.canonical).toBe("/about");
    expect(aboutMetadata.openGraph?.url).toBe("/about");
    expect(aboutMetadata.openGraph?.title).toBe("About · Bain Luck");
    expect(Array.isArray(aboutMetadata.openGraph?.images)).toBe(true);
    expect((aboutMetadata.openGraph?.images as unknown[]).length).toBeGreaterThan(0);
    expect(aboutMetadata.twitter?.title).toBe("About · Bain Luck");
    expect(Array.isArray(aboutMetadata.twitter?.images)).toBe(true);
    expect((aboutMetadata.twitter?.images as unknown[]).length).toBeGreaterThan(0);
    expect(aboutMetadata.description).toBeUndefined();
    expect(aboutMetadata.openGraph?.title).not.toBe(homeSocialTitle);
    expect(aboutMetadata.twitter?.title).not.toBe(homeSocialTitle);
  });

  it("#14659 Preferences card shows approved plain copy without host names or muted grey walls", () => {
    /* eslint-disable @typescript-eslint/no-var-requires */
    const {
      TelemetryPreferences,
    } = require("@/components/Analytics/TelemetryPreferences");
    /* eslint-enable @typescript-eslint/no-var-requires */
    const markup = renderToStaticMarkup(
      React.createElement(TelemetryPreferences),
    );
    const plain = normalize(markup.replace(/<[^>]+>/g, " ").replace(/\s+([.,])/g, "$1"));

    expect(plain).toContain(
      "We count how Bain Luck is used so we can make it better. The detailed kind of measuring is on only if you say yes, and you can switch it off.",
    );
    expect(plain).toContain(
      "Our web host measures how fast each page loaded and counts visits by page, country and kind of device. Neither sets a cookie, reads anything from your browser or can recognize you on your next visit.",
    );
    expect(plain).toContain("More detail on our Privacy page.");
    expect(markup).not.toContain("text-text-muted");
    expect(markup).toContain("aria-pressed");
    expect(markup).toContain("Allow analytics");
    expect(markup).toContain("Turn analytics off");
    expect(prefsSource).toContain("text-sm text-text-primary leading-relaxed");
  });
});
