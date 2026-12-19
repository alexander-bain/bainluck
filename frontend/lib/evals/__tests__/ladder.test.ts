import { ALL_COPY_BANS, SUPPLIER_PROSE_BANS, findBannedCopy, type CopyBan } from "@/lib/copyBans";
import { EVALS_COPY_RULES } from "@/lib/evals/copyRules";
import { LADDER_COPY } from "@/lib/evals/copy";
import { LADDER_AREAS, LADDER_STEP_ORDER, type LadderCount } from "@/lib/evals/ladder";

const BANS: CopyBan[] = [...ALL_COPY_BANS, ...SUPPLIER_PROSE_BANS, ...EVALS_COPY_RULES];

function countStrings(count: LadderCount): string[] {
  if (count.kind === "pair") {
    return [count.before, count.middle, count.after];
  }
  if (count.kind === "comparison") {
    return [count.before, count.middle, count.after];
  }
  return count.before ? [count.before, count.after] : [count.after];
}

function allLadderStrings(): string[] {
  const out: string[] = [];
  for (const area of LADDER_AREAS) {
    out.push(area.name);
    if (area.note) {
      out.push(area.note.truth.source.label);
      for (const item of area.note.items) {
        out.push(...countStrings(item));
      }
      if (area.note.footnote) out.push(area.note.footnote);
      if (area.note.footnoteSource) out.push(area.note.footnoteSource.label);
    }
    for (const key of LADDER_STEP_ORDER) {
      const cell = area.steps[key];
      out.push(cell.summary);
      if (cell.count) {
        out.push(...countStrings(cell.count));
      }
      if (cell.waitsOn) out.push(cell.waitsOn);
      if (cell.truth) out.push(cell.truth.source.label);
    }
  }
  return out;
}

describe("Call 362 /evals four-step ladder record", () => {
  beforeEach(() => {
    jest.useFakeTimers({ now: new Date("2026-12-14T20:00:00Z") });
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  it("lists eight active area rows (separating singles found, combinations found, and ranking on the same pool) plus one combined row for the four not-started areas, each with all four steps", () => {
    expect(LADDER_AREAS).toHaveLength(9);
    const byKey = Object.fromEntries(LADDER_AREAS.map((a) => [a.key, a]));
    expect(byKey["singles-found"].name).toBe("Singles found");
    expect(byKey["combinations-found"].name).toBe("Combinations found");
    expect(byKey["ranking-same-pool"].name).toBe("Ranking on the same pool");
    expect(byKey["not-started-areas"].name).toBe("Collections, visual forms, screens, feed order");
    for (const area of LADDER_AREAS) {
      for (const stepKey of LADDER_STEP_ORDER) {
        expect(area.steps[stepKey]).toBeDefined();
      }
    }
  });

  it("dates and sources only cells that hold a figure, marks ungraded work under_way, and never marks a step met", () => {
    const byKey = Object.fromEntries(LADDER_AREAS.map((a) => [a.key, a]));
    expect(byKey["daily-cards"].steps.strongModel.status).toBe("under_way");
    expect(byKey["rodeo-cards"].steps.strongModel.status).toBe("under_way");
    expect(byKey["daily-cards"].steps.humanGrades.status).toBe("under_way");
    expect(byKey["rodeo-cards"].steps.humanGrades.status).toBe("under_way");
    expect(byKey["groupings"].steps.humanGrades.status).toBe("under_way");

    for (const area of LADDER_AREAS) {
      for (const stepKey of LADDER_STEP_ORDER) {
        const cell = area.steps[stepKey];
        if (cell.count) {
          expect(cell.truth).toBeDefined();
          expect(cell.truth?.asOf).toMatch(/^\d{4}-\d{2}-\d{2}$/);
          expect(cell.truth?.source.href).toMatch(/^https:\/\/github\.com\//);
        } else {
          expect(cell.truth).toBeUndefined();
        }
        // Step reads "met" only after Fable posts the figure that meets it.
        expect(cell.status).not.toBe("met");
      }
    }
  });

  it("carries the exact totals and sources from Call 362 and Fable's #15781 review", () => {
    const byKey = Object.fromEntries(LADDER_AREAS.map((a) => [a.key, a]));
    expect(byKey["daily-cards"].steps.humanGrades.count).toBeUndefined();
    expect(byKey["daily-cards"].steps.judgeAgreement.count).toMatchObject({
      kind: "ratio",
      numerator: 22,
      denominator: 60,
    });
    expect(byKey["rodeo-cards"].steps.humanGrades.count).toBeUndefined();
    expect(byKey["search"].steps.strongModel.count).toMatchObject({
      kind: "ratio",
      numerator: 0,
      denominator: 72,
    });
    expect(byKey["search"].steps.strongModel.truth?.source.href).toContain("7773343076");
    expect(byKey["search"].steps.cheaperModel.status).toBe("not_applicable");
    expect(byKey["content-understanding"].steps.strongModel.count).toMatchObject({
      kind: "pair",
      first: 200,
      second: 70,
    });
    expect(byKey["content-understanding"].steps.strongModel.issueNumber).toBe(13897);
    expect(byKey["content-understanding"].steps.strongModel.truth?.source.href).toContain("7240781956");
    expect(byKey["groupings"].steps.humanGrades.count).toBeUndefined();
    expect(byKey["groupings"].steps.strongModel.status).toBe("not_started");
    expect(byKey["singles-found"].steps.strongModel.status).toBe("not_started");
    expect(byKey["singles-found"].steps.humanGrades.count).toMatchObject({
      kind: "pair",
      first: 164,
      second: 125,
    });
    expect(byKey["singles-found"].steps.humanGrades.truth?.source.href).toContain("7807209293");
    expect(byKey["singles-found"].steps.judgeAgreement.status).toBe("not_started");
    for (const key of ["combinations-found", "ranking-same-pool"] as const) {
      for (const stepKey of LADDER_STEP_ORDER) {
        expect(byKey[key].steps[stepKey].status).toBe("not_started");
        expect(byKey[key].steps[stepKey].summary).toContain("Not measured");
        expect(byKey[key].steps[stepKey].count).toBeUndefined();
        expect(byKey[key].steps[stepKey].truth).toBeUndefined();
      }
    }
    expect(byKey["combinations-found"].steps.strongModel.summary).not.toContain(
      "no blind trial of real combinations yet",
    );
    expect(byKey["combinations-found"].note).toBeDefined();
    expect(byKey["combinations-found"].note?.truth.asOf).toBe("2026-12-18");
    expect(byKey["combinations-found"].note?.truth.source.href).toContain("7862190625");
    expect(byKey["combinations-found"].note?.items).toEqual([
      expect.objectContaining({
        kind: "comparison",
        firstNumerator: 18,
        firstDenominator: 78,
        secondNumerator: 8,
        secondDenominator: 78,
      }),
      expect.objectContaining({
        kind: "comparison",
        before: expect.stringContaining("Both AI readers picked the pair as a standout"),
        firstNumerator: 2,
        firstDenominator: 65,
        secondNumerator: 0,
        secondDenominator: 63,
        after: expect.stringContaining("Human appeal is unknown."),
      }),
    ]);
    const secondComboItem = byKey["combinations-found"].note?.items[1];
    expect(secondComboItem?.before).toContain("neither AI reader picked either part alone");
    expect(secondComboItem?.after).toContain("shuffled");
    for (const item of byKey["combinations-found"].note?.items ?? []) {
      expect(item.before).not.toContain("Exceptional pairs from ordinary parts");
      expect(item.after).not.toContain("Exceptional pairs from ordinary parts");
    }
    expect(byKey["combinations-found"].note?.footnote).toContain("link recovery only");
    expect(byKey["combinations-found"].note?.footnoteSource?.href).toContain("7862548817");
  });

  it("passes all site-wide and /evals copy bans, uses no bare digits or long dashes, and keeps totals-only wording (804: A)", () => {
    const strings = [...allLadderStrings(), LADDER_COPY.lead, LADDER_COPY.heading];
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
