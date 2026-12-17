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
        if (cell.count.kind === "pair") {
          out.push(cell.count.before, cell.count.middle, cell.count.after);
        } else {
          if (cell.count.before) out.push(cell.count.before);
          out.push(cell.count.after);
        }
      }
      if (cell.waitsOn) out.push(cell.waitsOn);
      if (cell.truth) out.push(cell.truth.source.label);
    }
  }
  return out;
}

describe("Call 362 /evals four-step ladder record", () => {
  it("lists six active area rows plus one combined row for the four not-started areas, each with all four steps", () => {
    expect(LADDER_AREAS).toHaveLength(7);
    const byKey = Object.fromEntries(LADDER_AREAS.map((a) => [a.key, a]));
    expect(byKey["fun-or-not"].name).toBe("Fun or not");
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
    expect(byKey["groupings"].steps.strongModel.count).toMatchObject({
      kind: "ratio",
      numerator: 2,
      denominator: 56,
    });
    expect(byKey["groupings"].steps.strongModel.truth?.source.href).toContain("7783541643");
    expect(byKey["fun-or-not"].steps.strongModel.count).toMatchObject({
      kind: "ratio",
      numerator: 48,
      denominator: 218,
    });
    expect(byKey["fun-or-not"].steps.humanGrades.count).toMatchObject({
      kind: "pair",
      first: 164,
      second: 125,
    });
    expect(byKey["fun-or-not"].steps.judgeAgreement.count).toMatchObject({
      kind: "ratio",
      numerator: 130,
      denominator: 164,
    });
    expect(byKey["fun-or-not"].steps.judgeAgreement.truth?.source.href).toContain("7807209293");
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
