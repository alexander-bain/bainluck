import fs from "fs";
import path from "path";

describe("/admin/guess-quality page contracts (#14495)", () => {
  const pagePath = path.join(process.cwd(), "app/admin/guess-quality/page.tsx");
  const headerPath = path.join(process.cwd(), "components/admin/PageHeader.tsx");
  const sidebarPath = path.join(process.cwd(), "components/admin/AdminSidebar.tsx");

  it("includes required GA4 tracking hooks unconditionally, uses light-mode design tokens only, and links in AdminSidebar", () => {
    const src = fs.readFileSync(pagePath, "utf-8");
    const headerSrc = fs.readFileSync(headerPath, "utf-8");
    const sidebar = fs.readFileSync(sidebarPath, "utf-8");

    expect(src).toContain("usePageTracking(");
    expect(src).toContain("useScrollDepth(");
    expect(src).toContain("useEngagementTime(");
    expect(src).toContain("/api/guess/admin/quality");
    expect(src).toContain("One Row Per PT Day");
    expect(src).toContain("Roast lines rated good or better");
    expect(src).toContain("Guesses within 10 points");
    expect(src).toContain("Cards you rated");
    expect(src).toContain("Days shown");
    expect(src).toContain('data-testid="good-day-guide"');
    expect(src).toContain("Exact / Within 10");
    expect(src).toContain("restatement (");
    expect(src).toContain("/100 judge");
    expect(src).not.toContain("Tap / ≤10");
    expect(src).toContain("roast_good_plus_share");
    expect(src).toContain("ratings_available");
    expect(src).toContain("Ratings unavailable");
    expect(src).toContain('data-testid="ratings-unavailable-banner"');
    expect(src).toContain("Stock cards");
    expect(src).toContain("fallback_reason");
    expect(src).toContain('data-testid="fallback-reason"');
    expect(src).toContain("down_unknown_subject");
    expect(src).toContain("down_too_hard");
    expect(src).toContain("too hard");
    expect(src).toContain("down_too_obvious");
    expect(src).toContain("down_confusing");
    expect(src).toContain("down_not_interesting");

    // Light mode design system invariant: no dark: utility classes or raw hex colors
    expect(src).not.toMatch(/\bdark:/);
    expect(src).not.toMatch(/#[0-9a-fA-F]{3,8}/);

    // Shared admin header subtitle and Target line use readable contrast tokens
    expect(headerSrc).toContain("text-xs text-text-secondary-strong mt-0.5");
    expect(headerSrc).toContain("text-xs text-text-secondary-strong mt-1.5");

    // Wired in admin sidebar
    expect(sidebar).toContain('href: "/admin/guess-quality"');
  });
});
