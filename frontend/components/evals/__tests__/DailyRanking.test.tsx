/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import DailyRanking from "@/components/evals/DailyRanking";
import { ALL_COPY_BANS, SUPPLIER_PROSE_BANS, findBannedCopy, type CopyBan } from "@/lib/copyBans";
import { EVALS_COPY_RULES } from "@/lib/evals/copyRules";
import {
  DAILY_RANKING_COPY,
  DAILY_RANKING_MEASURES,
  DAILY_RANKING_VERDICTS,
  isDailyRankingWin,
  readDailyRankingDays,
  type DailyRankingDay,
} from "@/lib/evals/dailyRanking";
import { scanEvalsDom } from "@/lib/evals/scanEvalsDom";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const BANS: CopyBan[] = [...ALL_COPY_BANS, ...SUPPLIER_PROSE_BANS, ...EVALS_COPY_RULES];

const HOLD_DAY: DailyRankingDay = {
  area: "fun",
  day: "2025-03-09",
  graded: 104,
  eligible: 104,
  decision: "hold",
  champion: { great_20: 4, great_or_keep_20: 15, subjects_20: 16 },
  challenger: { great_20: 5, great_or_keep_20: 14, subjects_20: 18 },
};

function renderOffline(props: React.ComponentProps<typeof DailyRanking>): HTMLElement {
  const host = document.createElement("div");
  const root = createRoot(host);
  act(() => {
    root.render(<DailyRanking {...props} />);
  });
  const copy = host.cloneNode(true) as HTMLElement;
  act(() => {
    root.unmount();
  });
  expect(scanEvalsDom(copy)).toEqual({
    bareNumbers: [],
    figuresInPlanned: [],
    figuresOutsideScope: [],
  });
  return copy;
}

describe("DailyRanking (Call 438, offline 860 view)", () => {
  beforeEach(() => {
    jest.useFakeTimers({ now: new Date("2025-03-10T20:00:00Z") });
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  it("shows two methods on the same day, exact dates, and earlier days collapsed", () => {
    const page = renderOffline({
      data: {
        days: [HOLD_DAY, { ...HOLD_DAY, day: "2025-03-08", decision: "baseline" }],
      },
    });
    const first = page.querySelector('[data-testid="daily-ranking-day-2025-03-09"]');
    expect(first).not.toBeNull();
    expect(first?.getAttribute("data-daily-ranking-decision")).toBe("hold");
    expect(first?.getAttribute("data-daily-ranking-win")).toBe("false");
    expect(Array.from(first!.querySelectorAll("tbody td")).map((n) => n.textContent)).toEqual([
      "4",
      "5",
      "15",
      "14",
      "16",
      "18",
    ]);
    expect(first?.querySelector("[data-evals-figure]")?.getAttribute("data-as-of")).toBe(
      HOLD_DAY.day,
    );
    expect(page.querySelector("details")?.textContent).toContain("First complete review");
    expect(page.textContent).toContain("current ranking stays");
  });

  it("renders a genuine zero as a Figure value rather than Unscored", () => {
    const zeroDay: DailyRankingDay = {
      ...HOLD_DAY,
      day: "2025-03-07",
      champion: { great_20: 0, great_or_keep_20: 12, subjects_20: 16 },
      challenger: { great_20: 3, great_or_keep_20: 14, subjects_20: 17 },
    };
    const page = renderOffline({ data: { days: [zeroDay] } });
    const zeroFigure = page.querySelector('[data-evals-figure][data-value="0"]');
    expect(zeroFigure).not.toBeNull();
    expect(zeroFigure?.textContent).toBe("0");
    expect(page.textContent).not.toContain("Unscored");
  });

  it("renders an unanswered leader as Unscored and fails closed on missing counts inside a side", () => {
    const unansweredDay: DailyRankingDay = {
      ...HOLD_DAY,
      day: "2025-03-06",
      graded: 80,
      eligible: 104,
      decision: "incomplete",
      challenger: null,
    };
    const page = renderOffline({ data: { days: [unansweredDay] } });
    expect(
      page.querySelector('[data-testid="daily-ranking-unscored-2025-03-06-challenger-great_20"]')
        ?.textContent,
    ).toBe("Unscored");
    expect(page.querySelector('[data-evals-figure][data-value="0"]')).toBeNull();

    const missingCountNull = {
      ...HOLD_DAY,
      champion: { great_20: null, great_or_keep_20: 14, subjects_20: 16 },
    };
    const missingCountUndef = {
      ...HOLD_DAY,
      challenger: { great_20: undefined, great_or_keep_20: 14, subjects_20: 16 },
    };
    expect(readDailyRankingDays({ days: [missingCountNull] })).toBeNull();
    expect(readDailyRankingDays({ days: [missingCountUndef] })).toBeNull();
    const unavailable = renderOffline({ data: { days: [missingCountNull] } });
    expect(unavailable.textContent).toContain("Daily rankings are unavailable.");
    expect(unavailable.querySelector('[data-evals-figure][data-value="0"]')).toBeNull();
  });

  it("renders a missing side on baseline or incomplete days as Unscored, never zero", () => {
    const baselineNoChallenger: DailyRankingDay = {
      ...HOLD_DAY,
      day: "2025-03-05",
      decision: "baseline",
      challenger: null,
    };
    const incompleteNoChampion: DailyRankingDay = {
      ...HOLD_DAY,
      day: "2025-03-04",
      graded: 40,
      eligible: 104,
      decision: "incomplete",
      champion: null,
    };
    const page = renderOffline({ data: { days: [baselineNoChallenger, incompleteNoChampion] } });
    expect(
      page.querySelector('[data-testid="daily-ranking-unscored-2025-03-05-challenger-great_20"]')
        ?.textContent,
    ).toBe("Unscored");
    expect(
      page.querySelector('[data-testid="daily-ranking-unscored-2025-03-04-champion-subjects_20"]')
        ?.textContent,
    ).toBe("Unscored");
    expect(page.querySelector('[data-evals-figure][data-value="0"]')).toBeNull();
  });

  it("never lets an incomplete day look like a win even when challenger leads", () => {
    const incompleteLead: DailyRankingDay = {
      ...HOLD_DAY,
      day: "2025-03-09",
      graded: 62,
      eligible: 104,
      decision: "incomplete",
      champion: { great_20: 4, great_or_keep_20: 12, subjects_20: 16 },
      challenger: { great_20: 9, great_or_keep_20: 17, subjects_20: 18 },
    };
    const page = renderOffline({ data: { days: [incompleteLead] } });
    const article = page.querySelector('[data-testid="daily-ranking-day-2025-03-09"]');
    expect(article?.getAttribute("data-daily-ranking-decision")).toBe("incomplete");
    expect(article?.getAttribute("data-daily-ranking-win")).toBe("false");
    expect(page.textContent).toContain("Partial review. The current ranking stays.");
    expect(page.textContent).toContain("62 of 104");
    expect(page.textContent).not.toContain("earned the next turn");
    expect(page.textContent?.toLowerCase()).not.toMatch(/\bwon\b|\bwins\b/);

    // Parser rejects promote when incomplete or when either side is null.
    expect(readDailyRankingDays({ days: [{ ...incompleteLead, decision: "promote" }] })).toBeNull();
    expect(
      readDailyRankingDays({ days: [{ ...HOLD_DAY, decision: "promote", champion: null }] }),
    ).toBeNull();
    expect(
      readDailyRankingDays({ days: [{ ...HOLD_DAY, decision: "promote", challenger: null }] }),
    ).toBeNull();

    // A complete promote day at or above all three visible thresholds is a win.
    const promoteDay: DailyRankingDay = {
      ...HOLD_DAY,
      challenger: { great_20: 7, great_or_keep_20: 16, subjects_20: 18 },
      decision: "promote",
    };
    const promotedPage = renderOffline({ data: { days: [promoteDay] } });
    expect(
      promotedPage
        .querySelector('[data-testid="daily-ranking-day-2025-03-09"]')
        ?.getAttribute("data-daily-ranking-win"),
    ).toBe("true");
    expect(promotedPage.textContent).toContain("The challenger earned the next turn.");
  });

  it("rejects impossible top-20 totals when fewer than 20 markets are graded, while allowing null sides", () => {
    const scoredZero: DailyRankingDay = {
      ...HOLD_DAY,
      graded: 0,
      eligible: 104,
      decision: "incomplete",
      champion: { great_20: 4, great_or_keep_20: 15, subjects_20: 16 },
      challenger: { great_20: 10, great_or_keep_20: 18, subjects_20: 18 },
    };
    const scoredNineteenBoth: DailyRankingDay = { ...scoredZero, graded: 19 };
    const scoredNineteenOne: DailyRankingDay = { ...scoredZero, graded: 19, challenger: null };

    expect(readDailyRankingDays({ days: [scoredZero] })).toBeNull();
    expect(readDailyRankingDays({ days: [scoredNineteenBoth] })).toBeNull();
    expect(readDailyRankingDays({ days: [scoredNineteenOne] })).toBeNull();

    const rejectedPage = renderOffline({ data: { days: [scoredZero] } });
    expect(rejectedPage.textContent).toContain("Daily rankings are unavailable.");
    expect(rejectedPage.querySelector('[data-evals-figure][data-value="4"]')).toBeNull();

    // Valid controls: 0 and 19 graded with both sides null, and 20 graded with a scored side.
    const validZero: DailyRankingDay = {
      ...HOLD_DAY,
      graded: 0,
      eligible: 104,
      decision: "incomplete",
      champion: null,
      challenger: null,
    };
    const validNineteen: DailyRankingDay = { ...validZero, graded: 19 };
    const validTwenty: DailyRankingDay = {
      ...validZero,
      day: "2025-03-08",
      graded: 20,
      champion: { great_20: 4, great_or_keep_20: 12, subjects_20: 16 },
    };
    expect(readDailyRankingDays({ days: [validZero] })).toEqual([validZero]);
    expect(readDailyRankingDays({ days: [validNineteen] })).toEqual([validNineteen]);
    expect(readDailyRankingDays({ days: [validTwenty] })).toEqual([validTwenty]);

    const zeroPage = renderOffline({ data: { days: [validZero] } });
    expect(zeroPage.textContent).toContain("0 of 104");
    expect(zeroPage.textContent).toContain("Unscored");
    expect(
      zeroPage
        .querySelector('[data-testid="daily-ranking-day-2025-03-09"]')
        ?.getAttribute("data-daily-ranking-win"),
    ).toBe("false");
  });

  it("bounds differences between two scored twenties by the extra answers above 20", () => {
    const sixGreatApart: DailyRankingDay = {
      ...HOLD_DAY,
      graded: 20,
      eligible: 104,
      decision: "incomplete",
      champion: { great_20: 4, great_or_keep_20: 15, subjects_20: 16 },
      challenger: { great_20: 10, great_or_keep_20: 18, subjects_20: 18 },
    };

    // Reject impossible differences at 20, 21, and 25 graded (needs at least 26).
    for (const graded of [20, 21, 25]) {
      expect(readDailyRankingDays({ days: [{ ...sixGreatApart, graded }] })).toBeNull();
    }
    const rejectedPage = renderOffline({ data: { days: [sixGreatApart] } });
    expect(rejectedPage.textContent).toContain("Daily rankings are unavailable.");
    expect(rejectedPage.querySelector('[data-evals-figure][data-value="10"]')).toBeNull();

    // Reject Keep-only/rest and subject-only violations at 21 graded (extra = 1).
    const keepOnlyDiffTwo: DailyRankingDay = {
      ...sixGreatApart,
      graded: 21,
      challenger: { great_20: 4, great_or_keep_20: 17, subjects_20: 16 },
    };
    const subjectDiffTwo: DailyRankingDay = {
      ...sixGreatApart,
      graded: 21,
      challenger: { great_20: 4, great_or_keep_20: 15, subjects_20: 18 },
    };
    expect(readDailyRankingDays({ days: [keepOnlyDiffTwo] })).toBeNull();
    expect(readDailyRankingDays({ days: [subjectDiffTwo] })).toBeNull();

    // Valid controls: identical twenties at 20, one scored side at 20, enough answers at 26 / 22.
    const identicalAtTwenty: DailyRankingDay = {
      ...sixGreatApart,
      graded: 20,
      challenger: { ...sixGreatApart.champion! },
    };
    const oneScoredAtTwenty: DailyRankingDay = {
      ...sixGreatApart,
      graded: 20,
      challenger: null,
    };
    const enoughForSixGreat: DailyRankingDay = { ...sixGreatApart, graded: 26 };
    const enoughForKeepOnly: DailyRankingDay = { ...keepOnlyDiffTwo, graded: 22 };
    const enoughForSubjects: DailyRankingDay = { ...subjectDiffTwo, graded: 22 };

    for (const valid of [
      identicalAtTwenty,
      oneScoredAtTwenty,
      enoughForSixGreat,
      enoughForKeepOnly,
      enoughForSubjects,
    ]) {
      expect(readDailyRankingDays({ days: [valid] })).toEqual([valid]);
    }
    const identicalPage = renderOffline({ data: { days: [identicalAtTwenty] } });
    expect(
      identicalPage
        .querySelector('[data-testid="daily-ranking-day-2025-03-09"]')
        ?.getAttribute("data-daily-ranking-win"),
    ).toBe("false");
    const twentySixPage = renderOffline({ data: { days: [enoughForSixGreat] } });
    expect(twentySixPage.textContent).toContain("26 of 104");
    expect(
      twentySixPage
        .querySelector('[data-testid="daily-ranking-day-2025-03-09"]')
        ?.getAttribute("data-daily-ranking-win"),
    ).toBe("false");
  });

  it("rejects visibly contradictory promote verdicts while leaving the statistical test on the server", () => {
    const losingPromote: DailyRankingDay = {
      ...HOLD_DAY,
      graded: 104,
      eligible: 104,
      decision: "promote",
      champion: { great_20: 4, great_or_keep_20: 15, subjects_20: 16 },
      challenger: { great_20: 1, great_or_keep_20: 3, subjects_20: 4 },
    };
    expect(isDailyRankingWin(losingPromote)).toBe(false);
    expect(readDailyRankingDays({ days: [losingPromote] })).toBeNull();
    const rejectedPage = renderOffline({ data: { days: [losingPromote] } });
    expect(rejectedPage.textContent).toContain("Daily rankings are unavailable.");
    expect(rejectedPage.textContent).not.toContain("earned the next turn");

    // Failing any single visible threshold rejects promote.
    const failingEachBar: DailyRankingDay[] = [
      // Only +1 Great (needs +2).
      {
        ...losingPromote,
        challenger: { great_20: 5, great_or_keep_20: 16, subjects_20: 17 },
      },
      // Lower Great or Keep than champion.
      {
        ...losingPromote,
        challenger: { great_20: 6, great_or_keep_20: 14, subjects_20: 17 },
      },
      // Subjects below minimum 16 even though champion had 14.
      {
        ...losingPromote,
        champion: { great_20: 4, great_or_keep_20: 15, subjects_20: 14 },
        challenger: { great_20: 6, great_or_keep_20: 15, subjects_20: 15 },
      },
      // Lower subjects than champion (16 < 17).
      {
        ...losingPromote,
        champion: { great_20: 4, great_or_keep_20: 15, subjects_20: 17 },
        challenger: { great_20: 6, great_or_keep_20: 15, subjects_20: 16 },
      },
    ];
    for (const badPromote of failingEachBar) {
      expect(isDailyRankingWin(badPromote)).toBe(false);
      expect(readDailyRankingDays({ days: [badPromote] })).toBeNull();
    }

    // Valid controls: exact threshold promote passes; hold clearing all three visible bars stays valid.
    const exactThresholdPromote: DailyRankingDay = {
      ...losingPromote,
      challenger: { great_20: 6, great_or_keep_20: 15, subjects_20: 16 },
    };
    expect(isDailyRankingWin(exactThresholdPromote)).toBe(true);
    expect(readDailyRankingDays({ days: [exactThresholdPromote] })).toEqual([
      exactThresholdPromote,
    ]);
    const exactPage = renderOffline({ data: { days: [exactThresholdPromote] } });
    expect(
      exactPage
        .querySelector('[data-testid="daily-ranking-day-2025-03-09"]')
        ?.getAttribute("data-daily-ranking-win"),
    ).toBe("true");
    expect(exactPage.textContent).toContain("The challenger earned the next turn.");

    const holdClearingVisibleBars: DailyRankingDay = {
      ...HOLD_DAY,
      champion: { great_20: 4, great_or_keep_20: 15, subjects_20: 16 },
      challenger: { great_20: 7, great_or_keep_20: 16, subjects_20: 18 },
      decision: "hold",
    };
    expect(isDailyRankingWin(holdClearingVisibleBars)).toBe(false);
    expect(readDailyRankingDays({ days: [holdClearingVisibleBars] })).toEqual([
      holdClearingVisibleBars,
    ]);
    const holdPage = renderOffline({ data: { days: [holdClearingVisibleBars] } });
    expect(holdPage.textContent).toContain("The challenger did not clear every check.");
  });

  it("handles invalid, empty, loading, error, and malformed payloads strictly", () => {
    expect(renderOffline({ loading: true }).textContent).toContain("Loading daily rankings");
    expect(renderOffline({ error: true }).textContent).toContain("Daily rankings are unavailable.");
    expect(renderOffline({ data: { days: [] } }).textContent).toContain("No blind comparisons");

    const invalidDay: DailyRankingDay = {
      ...HOLD_DAY,
      champion: null,
      challenger: null,
      decision: "invalid",
    };
    const invalidPage = renderOffline({ data: { days: [invalidDay] } });
    expect(invalidPage.textContent).toContain("We could not verify this review.");
    expect(invalidPage.textContent).toContain("Unscored");

    for (const bad of [
      [HOLD_DAY, HOLD_DAY],
      [{ ...HOLD_DAY, day: "2025-03-08" }, HOLD_DAY],
      [{ ...HOLD_DAY, graded: 0 }],
      [{ ...HOLD_DAY, decision: "toString" }],
      [{ ...HOLD_DAY, day: "2025-02-30" }],
      [{ ...HOLD_DAY, champion: { ...HOLD_DAY.champion!, great_20: 19 } }],
      [{ ...invalidDay, champion: HOLD_DAY.champion }],
      [null],
    ]) {
      expect(readDailyRankingDays({ days: bad })).toBeNull();
    }
  });

  it("passes all site-wide and /evals copy bans with no bare digits or long dashes", () => {
    const strings = [
      ...Object.values(DAILY_RANKING_VERDICTS),
      ...DAILY_RANKING_MEASURES.map(([, label]) => label),
      ...Object.values(DAILY_RANKING_COPY),
    ];
    const hits = strings.flatMap((text) =>
      findBannedCopy(text, BANS).map((h) => `${h.ban.id}: "${h.matched}" in "${h.context}"`),
    );
    expect(hits).toEqual([]);
    for (const s of strings) {
      expect(s).not.toContain("—");
      expect(s).not.toMatch(/\d/);
      expect(s).not.toMatch(/\bAlex\b/i);
    }
  });
});
