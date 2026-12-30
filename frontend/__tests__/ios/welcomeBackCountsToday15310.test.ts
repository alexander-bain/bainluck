/**
 * #15310: after today's game the Play tab said "Today's game is done." next to counts that left it out, until
 * the save reached the account. The counts add a game finished on the phone, once.
 */
import fs from "fs";
import path from "path";

const APP = path.resolve(__dirname, "../../../ios/Bain Luck/Bain Luck");
const source = fs.readFileSync(path.join(APP, "ViewModels/DailyGameViewModel12619.swift"), "utf8");

const body = (signature: string): string => {
  const start = source.indexOf(signature);
  expect(start).toBeGreaterThan(-1);
  return source.slice(start, source.indexOf("\n    }\n", start));
};

describe("the welcome back numbers on the Play tab (#15310)", () => {
  it("add today's finished game to both numbers until the account holds it", () => {
    const summary = body("func returningPlayDoorSummary(");
    expect(summary).toContain(
      "let today = hasCompletedTodayOnDevice(date: date) && restoredAccountIncludesDayPT != day ? 1 : 0",
    );
    expect(summary).toContain("gamesPlayed: accountDays + today");
    expect(summary).toContain("streakDays: max(0, restoredAccountStreak) + today");
  });

  it("leave today out of both numbers when its saved result cannot be opened", () => {
    const apply = body("private func applyAccountStats(");
    expect(apply).toContain("restoredAccountDaysPlayed = max(0, rawDays - leftOut)");
    expect(apply).toContain("restoredAccountStreak = max(0, response.dailyStreak - leftOut)");
  });
});
