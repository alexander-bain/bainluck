/**
 * #14562 (604: A) Item 1 — Owner category-limit controls & contract on /admin/access.
 */

import fs from "node:fs";
import path from "node:path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ children, href }: { children: React.ReactNode; href: string }) => (
    <a href={href}>{children}</a>
  ),
}));

let mockAccessLevel: "reader" | "labeler" | "admin" | "owner" = "owner";

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  useAdminAuth: () => ({
    secret: "owner-tok",
    mode: "account",
    email: "owner@example.com",
    accessLevel: mockAccessLevel,
    clearSecret: jest.fn(),
  }),
}));

import AdminAccessLevelsPage from "@/app/admin/access/page";

describe("#14562 owner category limits on /admin/access", () => {
  const accessPageSource = fs.readFileSync(
    path.resolve(__dirname, "../../app/admin/access/page.tsx"),
    "utf8",
  );

  it("renders the Label Categories column for owners and blocks non-owners", () => {
    mockAccessLevel = "owner";
    const ownerHtml = renderToStaticMarkup(<AdminAccessLevelsPage />);
    expect(ownerHtml).toContain("Account Access Levels");
    expect(ownerHtml).toContain("Label Categories");
    expect(ownerHtml).toContain("Helper labeling results");

    mockAccessLevel = "labeler";
    const labelerHtml = renderToStaticMarkup(<AdminAccessLevelsPage />);
    expect(labelerHtml).toContain("Owner access required");
    expect(labelerHtml).not.toContain("Label Categories");
  });

  it("wires PUT /api/admin/access-levels/{id} with label_allowed_categories and All categories reset", () => {
    expect(accessPageSource).toContain("label_allowed_categories");
    expect(accessPageSource).toContain("All categories");
    expect(accessPageSource).toContain("/api/admin/access-levels/${userId}");
    expect(accessPageSource).toContain("Updated categories for #");
    expect(accessPageSource).not.toMatch(/dark:|bg-slate-|text-white/);
  });
});
