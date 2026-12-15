/**
 * #14552 — /grade/label signed-out Google/Apple sign-in, reader wait state,
 * newcomer finish screen, and set progress badge/CTA order guard tests.
 * Uses synthetic test accounts only.
 */

import fs from "node:fs";
import path from "node:path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => null,
}));

import LabelAccessGate from "@/components/admin/LabelAccessGate";
import AdminSecretPrompt from "@/components/admin/AdminSecretPrompt";
import { formatPlainCheckResultLines } from "@/lib/ranking/unifiedLabelSession";

describe("#14552 helper sign-in & onboarding on /grade/label", () => {
  test("state 1 (signed out): shows plain 1-sentence welcome + Google/Apple sign-in and never an admin secret box", () => {
    const html = renderToStaticMarkup(React.createElement(LabelAccessGate, { signedIn: false }));
    expect(html).toContain("Help check how cards read");
    expect(html).toContain("Sign in with Google or Apple");
    expect(html).toContain("Continue with Google");
    expect(html).toContain("Continue with Apple");
    expect(html).not.toContain("Admin Access");
    expect(html).not.toContain("admin secret");
    expect(html).not.toContain("<input");
    expect(html).not.toContain('type="password"');
  });

  test("state 2 (signed in as reader): shows plain owner-approval note with nothing to type and no secret box", () => {
    const html = renderToStaticMarkup(
      React.createElement(LabelAccessGate, {
        signedIn: true,
        email: "casey.rivera@example.com",
      }),
    );
    expect(html).toContain("Waiting for account access");
    expect(html).toContain("casey.rivera@example.com");
    expect(html).toContain("owner needs to add this account");
    expect(html).not.toContain("<input");
    expect(html).not.toContain("<textarea");
    expect(html).not.toContain('type="password"');
    expect(html).not.toContain("Admin Access");
    expect(html).not.toContain("admin secret");
  });

  test("secret prompt remains intact for admin pages while /grade/label disables secret fallback", () => {
    const adminHtml = renderToStaticMarkup(
      React.createElement(AdminSecretPrompt, { rejected: false, onSubmit: () => {} }),
    );
    expect(adminHtml).toContain("Admin Access");
    expect(adminHtml).toContain('type="password"');

    const labelPageSrc = fs.readFileSync(
      path.resolve(__dirname, "../../app/grade/label/page.tsx"),
      "utf8",
    );
    expect(labelPageSrc).toContain('<AdminAuthProvider minLevel="labeler" allowSecretFallback={false}>');

    const providerSrc = fs.readFileSync(
      path.resolve(__dirname, "../../components/admin/AdminAuthProvider.tsx"),
      "utf8",
    );
    expect(providerSrc).toContain("allowSecretFallback = true");
    expect(providerSrc).toContain("<LabelAccessGate");
    expect(providerSrc).toContain("<AdminSecretPrompt");
  });

  test("finish screen keeps helper check result in plain words above peer comparison while hiding jargon", () => {
    const labelPageSrc = fs.readFileSync(
      path.resolve(__dirname, "../../app/grade/label/page.tsx"),
      "utf8",
    );
    expect(labelPageSrc).not.toContain("Batch Complete");
    expect(labelPageSrc).not.toContain("Built-in check cards");
    expect(labelPageSrc).not.toContain("formatCheckFeedbackLines");
    expect(labelPageSrc).toContain("formatPlainCheckResultLines");
    expect(
      labelPageSrc.indexOf("formatPlainCheckResultLines(summary.check_performance)"),
    ).toBeLessThan(labelPageSrc.indexOf("How your answers compare"));
    expect(labelPageSrc).toContain('"Done"');
    expect(labelPageSrc).toContain("left`");
    expect(labelPageSrc).toContain("View summary");
    expect(labelPageSrc).toContain("Continue (");

    expect(
      formatPlainCheckResultLines({
        planted_seen: 2,
        planted_caught: 2,
        catch_rate: 1,
        known_clean_seen: 2,
        false_alarms: 1,
        false_alarm_rate: 0.5,
        known_total: 4,
        known_exact_matches: 3,
        known_accuracy: 0.75,
      }),
    ).toEqual([
      "You caught 2 of the 2 planted mistakes.",
      "You flagged 1 card that was fine.",
    ]);
    expect(
      formatPlainCheckResultLines({
        planted_seen: 2,
        planted_caught: 2,
        catch_rate: 1,
        known_clean_seen: 2,
        false_alarms: 0,
        false_alarm_rate: 0,
        known_total: 4,
        known_exact_matches: 4,
        known_accuracy: 1,
      }),
    ).toEqual(["You caught 2 of the 2 planted mistakes."]);
    expect(
      formatPlainCheckResultLines({
        planted_seen: 1,
        planted_caught: 1,
        catch_rate: 1,
        known_clean_seen: 1,
        false_alarms: 0,
        false_alarm_rate: 0,
        known_total: 2,
        known_exact_matches: 2,
        known_accuracy: 1,
      }),
    ).toEqual(["You caught the 1 planted mistake."]);
    expect(
      formatPlainCheckResultLines({
        planted_seen: 3,
        planted_caught: 2,
        catch_rate: 2 / 3,
        known_clean_seen: 0,
        false_alarms: 0,
        false_alarm_rate: 0,
        known_total: 3,
        known_exact_matches: 2,
        known_accuracy: 2 / 3,
      }),
    ).toEqual(["You caught 2 of the 3 planted mistakes."]);

    const gateSrc = fs.readFileSync(
      path.resolve(__dirname, "../../components/admin/LabelAccessGate.tsx"),
      "utf8",
    );
    const stripComments = (src: string) =>
      src.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/.*$/gm, "");
    expect(stripComments(gateSrc)).not.toMatch(/\bdark:/);
    expect(stripComments(gateSrc)).not.toMatch(/#[0-9a-fA-F]{3,6}\b/);
    expect(stripComments(labelPageSrc)).not.toMatch(/\bdark:/);
    expect(stripComments(labelPageSrc)).not.toMatch(/#[0-9a-fA-F]{3,6}\b/);
  });
});
