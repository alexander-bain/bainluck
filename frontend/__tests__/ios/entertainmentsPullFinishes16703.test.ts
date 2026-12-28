/**
 * #16703: iOS ends a pull's own task when the page redraws under it, and the
 * request made in that task is called off with it. Entertainment then kept its
 * old numbers. Its pull works in a separate task, and the spinner waits for it.
 * Hosted checks compile no Swift, so this guard pins the line. The shared
 * `pullToRefresh` (#16713) does the same, so the page may use that instead.
 */

import { readFileSync } from "fs";
import { join } from "path";

const PAGE = join(__dirname, "../../..", "ios/Bain Luck/Bain Luck/Views/EntertainmentView.swift");

describe("a pull on Entertainment (#16703)", () => {
  it("finishes what it started", () => {
    const code = readFileSync(PAGE, "utf8").replace(/\s*\/\/.*$/gm, "");
    const pulls = code.match(/\.(refreshable|pullToRefresh)\b.*/g);
    expect(pulls).toHaveLength(1);
    expect([
      ".refreshable { await Task { await viewModel.load() }.value }",
      ".pullToRefresh { await viewModel.load() }",
    ]).toContain(pulls?.[0]);
  });
});
