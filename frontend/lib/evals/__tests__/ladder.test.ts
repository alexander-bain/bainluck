import { ALL_COPY_BANS, SUPPLIER_PROSE_BANS, findBannedCopy, type CopyBan } from "@/lib/copyBans";
import { EVALS_COPY_RULES } from "@/lib/evals/copyRules";
import { LADDER_COPY } from "@/lib/evals/copy";
import { LADDER_AREAS, LADDER_STEP_ORDER } from "@/lib/evals/ladder";

const BANS: CopyBan[] = [...ALL_COPY_BANS, ...SUPPLIER_PROSE_BANS, ...EVALS_COPY_RULES];

function allLadderStrings(): string[] {
  const out: string[] = [];
  for (const area of LADDER_AREAS) {
    out.push(area.name);
    for (const key of LADDER_STEP_ORDER) {
      const cell = area.steps[key];
      out.push(cell.summary);
      if (cell.count) {
        if (cell.count.before) out.push(cell.count.before);
        out.push(cell.count.after);
      }
      if (cell.waitsOn) out.push(cell.waitsOn);
      if (cell.truth) out.push(cell.truth.source.label);
    }
  }
  return out;
}

describe("Call 362 /evals four-step ladder record", () => {
  it("lists all nine areas, each with all four steps", () => {
    expect(LADDER_AREAS).toHaveLength(9);
    for (const area of LADDER_AREAS) {
      for (const stepKey of LADDER_STEP_ORDER) {
        expect(area.steps[stepKey]).toBeDefined();
      }
    }
  });

  it("dates and sources every count and every tested cell, never marking any step met prematurely", () => {
    for (const area of LADDER_AREAS) {
      for (const stepKey of LADDER_STEP_ORDER) {
        const cell = area.steps[stepKey];
        if (cell.count || cell.status === "tested_not_yet" || cell.status === "met") {
          expect(cell.truth).toBeDefined();
          expect(cell.truth?.asOf).toMatch(/^\d{4}-\d{2}-\d{2}$/);
          expect(cell.truth?.source.href).toMatch(/^https:\/\/github\.com\//);
        }
        // Step reads "met" only after Fable posts the figure that meets it.
        expect(cell.status).not.toBe("met");
      }
    }
  });

  it("carries the exact first-data totals from Call 362", () => {
    const byKey = Object.fromEntries(LADDER_AREAS.map((a) => [a.key, a]));
    expect(byKey["daily-cards"].steps.humanGrades.count).toMatchObject({ kind: "single", value: 60 });
    expect(byKey["daily-cards"].steps.judgeAgreement.count).toMatchObject({
      kind: "ratio",
      numerator: 22,
      denominator: 60,
    });
    expect(byKey["rodeo-cards"].steps.humanGrades.count).toMatchObject({ kind: "single", value: 100 });
    expect(byKey["search"].steps.strongModel.count).toMatchObject({ kind: "single", value: 8 });
    expect(byKey["search"].steps.cheaperModel.status).toBe("not_applicable");
    expect(byKey["content-understanding"].steps.strongModel.count).toMatchObject({
      kind: "ratio",
      numerator: 70,
      denominator: 200,
    });
    expect(byKey["groupings"].steps.humanGrades.count).toMatchObject({ kind: "single", value: 47 });
  });

  it("passes all site-wide and /evals copy bans, uses no long dashes, and follows totals-only wording (804: A)", () => {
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
