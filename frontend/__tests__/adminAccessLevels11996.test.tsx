/**
 * #11996 (537: A) — 4-tier account access level UI & contract tests.
 */

import fs from "node:fs";
import path from "node:path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import {
  accessLevelMeets,
  probeAccessSession,
  readAccessWhoami,
  type AdminAccessLevel,
  type AdminRequiredLevel,
} from "@/lib/adminAccountSession";

const mockPageTracking = jest.fn();
const mockScrollDepth = jest.fn();
const mockEngagementTime = jest.fn();

jest.mock("@/hooks", () => ({
  usePageTracking: (arg: unknown) => mockPageTracking(arg),
  useScrollDepth: (arg: unknown) => mockScrollDepth(arg),
  useEngagementTime: (arg: unknown) => mockEngagementTime(arg),
}));

let mockAccessLevel: AdminAccessLevel | null = "reader";

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) =>
    React.createElement(React.Fragment, null, children),
  useAdminAuth: () => ({
    secret: "tok",
    mode: "account",
    email: "user@example.com",
    accessLevel: mockAccessLevel,
    clearSecret: jest.fn(),
  }),
}));

import AdminAccessLevelsPage from "@/app/admin/access/page";

describe("#11996 (537: A) 4-tier access level matrix on frontend gates", () => {
  const cases: Array<[AdminAccessLevel | null, AdminRequiredLevel, boolean]> = [
    [null, "labeler", false],
    ["reader", "labeler", false],
    ["labeler", "labeler", true],
    ["admin", "labeler", true],
    ["owner", "labeler", true],
    ["token", "labeler", true],
    [null, "admin", false],
    ["reader", "admin", false],
    ["labeler", "admin", false],
    ["admin", "admin", true],
    ["owner", "admin", true],
    ["token", "admin", true],
    [null, "owner", false],
    ["reader", "owner", false],
    ["labeler", "owner", false],
    ["admin", "owner", false],
    ["token", "owner", false],
    ["owner", "owner", true],
  ];

  it.each(cases)(
    "accessLevel=%p against minLevel=%p -> %p",
    (actual, minLevel, expected) => {
      expect(accessLevelMeets(actual, minLevel)).toBe(expected);
    }
  );

  it("reads /api/admin/access-levels/me cleanly and fails closed on invalid shapes", async () => {
    const labeler = await probeAccessSession({
      getToken: async () => "t1",
      whoami: async () => ({
        authorized: true,
        method: "account",
        email: "helper@example.com",
        display_name: "Helper One",
        access_level: "labeler",
        user_id: 502,
      }),
    });
    expect(labeler).toEqual({
      token: "t1",
      email: "helper@example.com",
      displayName: "Helper One",
      accessLevel: "labeler",
      userId: 502,
    });
    expect(readAccessWhoami({ authorized: false, access_level: "owner" }, "t1")).toBeNull();
  });

  it("refuses non-owners and opens for owner on /admin/access with GA4 hooks + light tokens", () => {
    mockAccessLevel = "admin";
    const deniedHtml = renderToStaticMarkup(React.createElement(AdminAccessLevelsPage));
    expect(deniedHtml).toContain("Owner access required");
    expect(deniedHtml).not.toContain("Stored Level");

    mockAccessLevel = "owner";
    const ownerHtml = renderToStaticMarkup(React.createElement(AdminAccessLevelsPage));
    expect(ownerHtml).toContain("Account Access Levels");
    expect(ownerHtml).toContain("Stored Level");
    expect(mockPageTracking).toHaveBeenCalledWith({
      pageType: "admin_dashboard",
      pageTitle: "Account Access",
    });
    expect(mockScrollDepth).toHaveBeenCalledWith({ pageType: "admin_dashboard" });
    expect(mockEngagementTime).toHaveBeenCalledWith({ pageType: "admin_dashboard" });

    const accessSrc = fs.readFileSync(
      path.resolve(__dirname, "../app/admin/access/page.tsx"),
      "utf-8"
    );
    expect(accessSrc).not.toMatch(/\bdark:/);
    expect(accessSrc).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);

    const labelPageSrc = fs.readFileSync(
      path.resolve(__dirname, "../app/grade/label/page.tsx"),
      "utf-8"
    );
    expect(labelPageSrc).toContain('minLevel="labeler"');
    expect(labelPageSrc).toContain("{isAccountLabeler ? (");
    expect(labelPageSrc).toContain("{accountDisplayName}");
    expect(labelPageSrc).not.toContain("Owner / gold reviewer</strong>\n              {\" \"}— leave unchecked");
  });
});
