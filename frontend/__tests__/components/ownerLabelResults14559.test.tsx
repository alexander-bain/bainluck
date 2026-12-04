/**
 * #14559 — Owner-only helper labeling results page & links tests.
 * Uses made-up helper names/emails only (never a real helper).
 */

import fs from "node:fs";
import path from "node:path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const mockPageTracking = jest.fn();
const mockScrollDepth = jest.fn();
const mockEngagementTime = jest.fn();

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), back: jest.fn() }),
  usePathname: () => "/grade/label/results",
  useSearchParams: () => new URLSearchParams(),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: (arg: unknown) => mockPageTracking(arg),
  useScrollDepth: (arg: unknown) => mockScrollDepth(arg),
  useEngagementTime: (arg: unknown) => mockEngagementTime(arg),
}));

let mockAuthState: {
  secret: string;
  mode: "secret" | "account";
  email: string | null;
  displayName: string | null;
  accessLevel: "reader" | "labeler" | "admin" | "owner" | null;
  clearSecret: jest.Mock;
} = {
  secret: "",
  mode: "account",
  email: null,
  displayName: null,
  accessLevel: null,
  clearSecret: jest.fn(),
};

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) =>
    React.createElement(React.Fragment, null, children),
  useAdminAuth: () => mockAuthState,
}));

import OwnerLabelResultsPage from "@/app/grade/label/results/page";
import UnifiedLabelPage from "@/app/grade/label/page";
import AdminAccessLevelsPage from "@/app/admin/access/page";
import {
  formatLabelResultTimestampPT,
  ownerLabelResultsPath,
} from "@/lib/ranking/unifiedLabelSession";

describe("#14559 owner helper labeling results", () => {
  beforeAll(() => {
    jest.useFakeTimers();
    jest.setSystemTime(new Date("2026-12-04T06:00:00Z"));
  });

  afterAll(() => {
    jest.useRealTimers();
  });

  beforeEach(() => {
    mockPageTracking.mockClear();
    mockScrollDepth.mockClear();
    mockEngagementTime.mockClear();
  });

  test("results route enforces owner-only view and registers all 3 GA4 hooks before returning", () => {
    for (const lvl of ["labeler", "admin", "reader", null] as const) {
      mockPageTracking.mockClear();
      mockScrollDepth.mockClear();
      mockEngagementTime.mockClear();
      mockAuthState = {
        secret: "tok-non-owner",
        mode: "account",
        email: "casey.rivera@example.com",
        displayName: "Casey Rivera",
        accessLevel: lvl,
        clearSecret: jest.fn(),
      };
      const html = renderToStaticMarkup(React.createElement(OwnerLabelResultsPage));
      expect(mockPageTracking).toHaveBeenCalledTimes(1);
      expect(mockScrollDepth).toHaveBeenCalledTimes(1);
      expect(mockEngagementTime).toHaveBeenCalledTimes(1);
      expect(html).toContain("Owner access required");
      expect(html).not.toContain("Helpers by set");
    }
  });

  test("owner sees helper results view and owner-only link on /grade/label and /admin/access", () => {
    mockAuthState = {
      secret: "tok-owner",
      mode: "account",
      email: "owner@example.com",
      displayName: "Owner",
      accessLevel: "owner",
      clearSecret: jest.fn(),
    };

    const resultsHtml = renderToStaticMarkup(React.createElement(OwnerLabelResultsPage));
    expect(mockPageTracking).toHaveBeenCalledTimes(1);
    expect(mockScrollDepth).toHaveBeenCalledTimes(1);
    expect(mockEngagementTime).toHaveBeenCalledTimes(1);
    expect(resultsHtml).toContain("Helper Labeling Results");
    expect(resultsHtml).toContain("Helpers by set");
    expect(resultsHtml).toContain("/grade/label");
    expect(resultsHtml).toContain("/admin/access");

    const accessHtml = renderToStaticMarkup(React.createElement(AdminAccessLevelsPage));
    expect(accessHtml).toContain("/grade/label/results");
    expect(accessHtml).toContain("Helper labeling results");

    const labelOwnerHtml = renderToStaticMarkup(React.createElement(UnifiedLabelPage));
    expect(labelOwnerHtml).toContain("/grade/label/results");
    expect(labelOwnerHtml).toContain("Helper results");

    // Helper and admin must never see the /grade/label/results link on /grade/label
    for (const nonOwner of ["labeler", "admin", null] as const) {
      mockAuthState = {
        secret: "tok-other",
        mode: nonOwner ? "account" : "secret",
        email: nonOwner ? "taylor.brooks@example.com" : null,
        displayName: nonOwner ? "Taylor Brooks" : null,
        accessLevel: nonOwner,
        clearSecret: jest.fn(),
      };
      const hiddenHtml = renderToStaticMarkup(React.createElement(UnifiedLabelPage));
      expect(hiddenHtml).not.toContain("/grade/label/results");
    }
  });

  test("timestamps format in Pacific time ending PT and test uses no owner names", () => {
    expect(formatLabelResultTimestampPT(null)).toBe("—");
    const pt = formatLabelResultTimestampPT("2026-12-04T04:25:00+00:00");
    expect(pt).toContain("Dec 3");
    expect(pt).toContain("8:25");
    expect(pt.endsWith(" PT")).toBe(true);

    const selfSrc = fs.readFileSync(
      path.join(process.cwd(), "__tests__/components/ownerLabelResults14559.test.tsx"),
      "utf8",
    );
    expect(selfSrc.toLowerCase()).not.toContain("a" + "lex demo");
    expect(selfSrc.toLowerCase()).not.toContain("a" + "lex.demo");
  });

  test("path helper and light-only design tokens are used cleanly", () => {
    expect(ownerLabelResultsPath()).toBe("/api/admin/ranking/label/results");
    const pageSrc = fs.readFileSync(
      path.join(process.cwd(), "app/grade/label/results/page.tsx"),
      "utf8",
    );
    expect(pageSrc).toContain("usePageTracking");
    expect(pageSrc).toContain("useScrollDepth");
    expect(pageSrc).toContain("useEngagementTime");
    expect(pageSrc).toContain("formatLabelResultTimestampPT");
    expect(pageSrc).toContain("text-text-secondary-strong");
    expect(pageSrc).not.toMatch(/\bdark:/);
    expect(pageSrc).not.toMatch(/#[0-9a-fA-F]{3,6}\b/);
  });
});
