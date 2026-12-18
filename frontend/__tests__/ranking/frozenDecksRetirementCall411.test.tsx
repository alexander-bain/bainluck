/**
 * Call 411 — Retire frozen grading decks that have ended markets shown as open
 * (/grade/forms, /grade/containers, /grade/screens) while keeping clean
 * frozen decks (/grade/sets-v2, /grade/size-pairs) linked in the inbox with
 * their frozen dates.
 */

import fs from "node:fs";
import path from "node:path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

jest.mock("@/hooks", () => ({
  usePageTracking: () => {},
  useScrollDepth: () => {},
  useEngagementTime: () => {},
}));

beforeAll(() => {
  jest.useFakeTimers({ now: new Date(Date.UTC(2026, 11, 17, 12, 0, 0)) });
});

afterAll(() => {
  jest.useRealTimers();
});

import GradeContainersDeckPage from "@/app/grade/containers/page";
import GradeFormsDeckPage from "@/app/grade/forms/page";
import ScreensPage from "@/app/grade/screens/page";

describe("Call 411 — retired frozen decks and clean deck frozen dates", () => {
  it("retires /grade/forms, /grade/containers, and /grade/screens with links to /grade/label", () => {
    const retiredPages = [
      {
        Component: GradeFormsDeckPage,
        heading: "Forms pile sort retired",
        noticeTestId: "forms-retired-notice",
      },
      {
        Component: GradeContainersDeckPage,
        heading: "Collections blind 20 retired",
        noticeTestId: "containers-retired-notice",
      },
      {
        Component: ScreensPage,
        heading: "Screens check retired",
        noticeTestId: "screens-retired-notice",
      },
    ];

    for (const { Component, heading, noticeTestId } of retiredPages) {
      const html = renderToStaticMarkup(React.createElement(Component));
      expect(html).toContain(heading);
      expect(html).toContain(`data-testid="${noticeTestId}"`);
      expect(html).toContain("Existing stored answers stay intact.");
      expect(html).toContain('href="/grade/label"');
      expect(html).toContain("Open the labeling inbox");
    }
  });

  it("drops retired deck links/probes and keeps clean frozen decks dated in inbox", () => {
    const rootDir = path.resolve(__dirname, "../..");
    for (const rel of [
      "app/grade/page.tsx",
      "app/grade/label/page.tsx",
      "lib/ranking/otherGradingInbox373.ts",
    ]) {
      const src = fs.readFileSync(path.join(rootDir, rel), "utf8");
      expect(src).not.toContain("/grade/forms");
      expect(src).not.toContain('href: "/grade/containers"');
      expect(src).not.toContain('href="/grade/containers"');
      expect(src).not.toContain("/grade/screens");
    }

    const inboxSrc = fs.readFileSync(
      path.join(rootDir, "lib/ranking/otherGradingInbox373.ts"),
      "utf8",
    );
    expect(inboxSrc).toContain('href: "/grade/sets-v2"');
    expect(inboxSrc).toContain("Cards frozen Nov 23, 2026");
    expect(inboxSrc).toContain('href: "/grade/size-pairs"');
    expect(inboxSrc).toContain("Cards frozen Nov 30, 2026");
  });
});
