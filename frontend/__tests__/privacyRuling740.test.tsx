/**
 * Ruling 740 — Short general Privacy page (`/privacy`).
 *
 * Replaces `frontend/app/privacy/page.tsx` with the seven headings and short
 * general sentences from Ruling 740 (#12538), keeping the contact email,
 * analytics hooks, and primary ink, while removing the daily-email row/switch
 * and all old "never" promises.
 */
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { readFileSync } from "fs";
import { join } from "path";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import PrivacyPage from "@/app/privacy/page";

function textOf(html: string): string {
  return html
    .replace(/<[^>]+>/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

describe("Ruling 740 — short privacy page", () => {
  it("renders the seven headings, the Ruling 740 copy, and none of the old page's 'never' lines", () => {
    const html = renderToStaticMarkup(<PrivacyPage />);
    const headings = Array.from(html.matchAll(/<h[12][^>]*>(.*?)<\/h[12]>/g)).map((m) =>
      textOf(m[1]),
    );

    expect(headings).toEqual([
      "Privacy",
      "What we keep",
      "What we use it for",
      "Who helps us",
      "Your choices",
      "Children",
      "Contact",
    ]);

    const visible = textOf(html);
    expect(visible).toContain("Updated December 2026");
    expect(visible).toContain(
      "Bain Luck shows what the world thinks will happen, as one clear percentage. You can use it without an account.",
    );
    expect(visible).toContain(
      "If you sign in: your name and email from Apple or Google, and what you do with your account, such as what you follow, your settings, and your games and scores.",
    );
    expect(visible).toContain(
      "If you play: your answers, your score, and the name shown with it. Scores on a board can be seen by other people.",
    );
    expect(visible).toContain("If you ask for them: notifications and email.");
    expect(visible).toContain(
      "If you write to us or send a report: what you send, including any picture.",
    );
    expect(visible).toContain(
      "As most apps and sites do: usage and device information, crash reports and server logs.",
    );
    expect(visible).toContain(
      "To run Bain Luck, improve it, and tell people about it. We keep information for as long as we need it for that.",
    );
    expect(visible).toContain(
      "Other companies help us run, measure and promote Bain Luck, such as hosting, sign-in, analytics, notifications, email and AI services. They handle information for that work.",
    );
    expect(visible).toContain(
      "You can turn notifications and email off. To delete your account or ask about your information, write to us. Where you live may give you more rights; write to us for those too.",
    );
    // Ruling 924: the page says what Meta is told before the site tells it.
    expect(visible).toContain(
      "If you come from one of our ads on Facebook or Instagram, we tell Meta when you play your fifth card, so it can show our ads to people who like to play. We do not send your answers, name or email. Meta&#x27;s code also collects your IP address, browser and device details and the page address, and uses cookies. Meta may use this to measure ads and choose who sees them, on its own apps and elsewhere.",
    );
    expect(visible).toContain(
      "If you do not want us to tell Meta, press Decline on the privacy notice before your fifth card, or press either button in Privacy choices",
    );
    expect(visible).toContain(
      "If your browser asks sites not to track or share, we do not tell Meta.",
    );
    expect(html).toContain('href="/preferences#telemetry"');
    expect(html).toContain('href="https://www.aboutads.info/choices"');
    expect(visible).toContain("Bain Luck is not for children under 13.");
    expect(visible).toContain("privacy@bainluck.com");
    expect(html).toContain('href="mailto:privacy@bainluck.com"');

    // None of the old page's "never" lines or removed daily-email copy.
    expect(visible.toLowerCase()).not.toContain("never");
    expect(visible).not.toContain("The short version");
    expect(visible).not.toContain("The daily email, if you ask for it");

    const source = readFileSync(join(__dirname, "..", "app", "privacy", "page.tsx"), "utf8");
    expect(source).toContain("usePageTracking");
    expect(source).toContain("useScrollDepth");
    expect(source).toContain("useEngagementTime");
    expect(source).not.toContain("SHOW_WEBSITE_DAILY_EMAIL_REMINDER");
    expect(source).not.toContain("text-text-secondary");
    expect(source).not.toContain("text-text-muted");
  });
});
