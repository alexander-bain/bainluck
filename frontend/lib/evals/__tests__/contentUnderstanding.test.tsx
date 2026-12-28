/**
 * @jest-environment jsdom
 */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import ContentUnderstandingSection from "@/components/evals/ContentUnderstandingSection";
import { loadCuScorecard, parseCuScorecard } from "@/lib/evals/contentUnderstanding";
import { scanEvalsDom } from "@/lib/evals/scanEvalsDom";
import { ALL_COPY_BANS, SUPPLIER_PROSE_BANS, findBannedCopy } from "@/lib/copyBans";
import { EVALS_COPY_RULES } from "@/lib/evals/copyRules";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;
let host: HTMLElement | null = null;

async function mount(node: React.ReactElement): Promise<HTMLElement> {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  await act(async () => {
    root?.render(node);
  });
  return host;
}

afterEach(async () => {
  if (root) {
    await act(async () => {
      root?.unmount();
    });
  }
  root = null;
  host?.remove();
  host = null;
});

describe("Content Understanding section on /evals (#13901)", () => {
  it("renders the checked-in pre-label scorecard as Not measured yet with zero figures or bare numbers", async () => {
    const scorecard = loadCuScorecard();
    expect(scorecard?.status).toBe("not_measured_yet");
    expect(scorecard?.asOf).toBe("2026-11-27");

    const el = await mount(<ContentUnderstandingSection scorecard={scorecard!} />);
    const repText = el.querySelector('[data-testid="evals-cu-repeatability"]')?.textContent ?? "";
    expect(repText).toContain(
      "Asked the same thing twice, the AI changed at least one answer on 70 of 200 markets. Measured Nov 27; the two runs cost 19 cents."
    );
    expect(el.querySelector('[data-testid="evals-cu-repeatability"] [data-truth-chip]')?.textContent).toContain(
      "LAST RUN · NOV 27"
    );
    expect(
      el.querySelector('[data-testid="evals-cu-repeatability"] a[href*="/issues/13899#issuecomment-7229828764"]')
    ).not.toBeNull();
    expect(
      Array.from(el.querySelectorAll('[data-testid="evals-cu-repeatability"] [data-evals-figure]') ?? []).map(
        (f) => f.textContent
      )
    ).toEqual(["70", "200", "19"]);

    const covText = el.querySelector('[data-testid="evals-cu-coverage"]')?.textContent ?? "";
    expect(covText).toContain(
      "Of the first 1,000 markets checked, 959 have a profile. Measured Nov 28, when the run had cost 93 cents."
    );
    expect(el.querySelector('[data-testid="evals-cu-coverage"] [data-truth-chip]')?.textContent).toContain(
      "LAST RUN · NOV 28"
    );
    expect(
      el.querySelector('[data-testid="evals-cu-coverage"] a[href*="/issues/1809#issuecomment-7246076244"]')
    ).not.toBeNull();
    expect(
      Array.from(el.querySelectorAll('[data-testid="evals-cu-coverage"] [data-evals-figure]') ?? []).map(
        (f) => f.textContent
      )
    ).toEqual(["1,000", "959", "93"]);

    const faultLib = el.querySelector('[data-testid="evals-cu-fault-library"]');
    const faultText = faultLib?.textContent ?? "";
    expect(faultText).toContain("Fault library");
    expect(faultText).toContain("25 frozen grading cases across 7 rule groups with zero AI calls.");
    expect(faultLib?.querySelector("[data-truth-chip]")?.textContent).toContain("LAST RUN · DEC 27");
    expect(
      faultLib?.querySelector('a[href*="/blob/master/backend/tests/evals/test_cu_fault_library_13901.py"]')
    ).not.toBeNull();
    expect(faultLib?.querySelectorAll("[data-cu-fault-group]")).toHaveLength(7);

    const unmeasured = el.querySelector('[data-testid="evals-cu-unmeasured"]');
    const statusText = unmeasured?.textContent ?? "";
    expect(statusText).toContain("Not measured yet as of Nov 27");
    expect(unmeasured?.querySelector("time")?.getAttribute("dateTime")).toBe("2026-11-27");
    expect(unmeasured?.querySelectorAll("[data-evals-figure]")).toHaveLength(0);
    expect(el.querySelectorAll('[data-testid="evals-cu-planned-slices"] [data-cu-planned-slice]')).toHaveLength(4);
    expect(el.querySelector('[data-cu-group="code"] [data-cu-planned-field="liveness"]')?.textContent).toBe("Trading activity");
    expect(el.querySelector('[data-cu-group="model"] [data-cu-planned-field="topic"]')?.textContent).toBe("Topic");
    for (const sharedField of ["geography", "event_date", "stakes", "breadth", "junk_flags"]) {
      expect(el.querySelector(`[data-cu-group="code"] [data-cu-planned-field="${sharedField}"]`)).not.toBeNull();
      expect(el.querySelector(`[data-cu-group="model"] [data-cu-planned-field="${sharedField}"]`)).not.toBeNull();
    }

    expect(scanEvalsDom(el)).toEqual({ bareNumbers: [], figuresInPlanned: [], figuresOutsideScope: [] });
    const hits = findBannedCopy((el.textContent ?? "").replace(/\s+/g, " "), [
      ...ALL_COPY_BANS,
      ...SUPPLIER_PROSE_BANS,
      ...EVALS_COPY_RULES,
    ]);
    expect(hits).toEqual([]);
    expect(el.textContent).not.toContain("said not known");
  });

  it("renders measured per-field code/model columns, cost, revision and slices under Figure rules", async () => {
    const measured = parseCuScorecard({
      status: "measured",
      as_of: "2026-12-11",
      dataset: "sealed",
      writer_rev: 10,
      model: "gpt-4o-mini",
      market_count: 300,
      cost: { total_usd: 0.14, per_market_usd: 0.000467 },
      decider_totals: {
        code: { right: 590, wrong: 5, blank: 0, said_not_known: 5, total: 600 },
        model: { right: 280, wrong: 12, blank: 4, said_not_known: 4, total: 300 },
      },
      fields: [
        {
          field: "liveness",
          label: "Trading activity",
          decided_by: "code",
          code: { right: 298, wrong: 2, blank: 0, said_not_known: 0, total: 300 },
          model: { right: 0, wrong: 0, blank: 0, said_not_known: 0, total: 0 },
          total: { right: 298, wrong: 2, blank: 0, said_not_known: 0, total: 300 },
        },
        {
          field: "topic",
          label: "Topic",
          decided_by: "model",
          code: { right: 0, wrong: 0, blank: 0, said_not_known: 0, total: 0 },
          model: { right: 280, wrong: 12, blank: 4, said_not_known: 4, total: 300 },
          total: { right: 280, wrong: 12, blank: 4, said_not_known: 4, total: 300 },
        },
      ],
      slices: {
        by_venue: {
          site_a: {
            market_count: 150,
            decider_totals: {
              code: { right: 295, wrong: 5, blank: 0, said_not_known: 0, total: 300 },
              model: { right: 140, wrong: 6, blank: 2, said_not_known: 2, total: 150 },
            },
          },
          site_b: { market_count: 150, decider_totals: {} },
        },
        by_exposure: {
          readers_see: { market_count: 200, decider_totals: {} },
          rest: { market_count: 100, decider_totals: {} },
        },
      },
    });
    expect(measured?.status).toBe("measured");

    const el = await mount(<ContentUnderstandingSection scorecard={measured!} />);
    expect(el.querySelector('[data-truth-scope="last_run"]')).not.toBeNull();
    expect(el.querySelector('[data-cu-row="liveness"] [data-cu-decider="code"]')?.textContent).toContain("99%");
    expect(el.querySelector('[data-cu-row="liveness"] [data-cu-decider="code"]')?.textContent).toContain("298");
    expect(el.querySelector('[data-cu-row="topic"] [data-cu-decider="model"]')?.textContent).toContain("93%");
    expect(el.querySelector('[data-cu-row="topic"] [data-cu-decider="model"]')?.textContent).toContain("280");
    expect(el.querySelector('[data-cu-row="totals"] [data-cu-decider="code"]')?.textContent).toContain("590");
    expect(el.querySelector('[data-cu-row="totals"] [data-cu-decider="model"]')?.textContent).toContain("280");
    expect(el.querySelector('[data-cu-slice="by_venue"] [data-cu-slice-decider="code"]')?.textContent).toContain("295 right of 300");
    expect(el.querySelector('[data-cu-slice="by_venue"] [data-cu-slice-decider="model"]')?.textContent).toContain("140 right of 150");
    expect(el.querySelector('[data-cu-slice="by_exposure"]')?.textContent).toContain("What readers see");
    expect(el.textContent).toContain("$0.140");
    expect(el.textContent).toContain("$0.0005 per market");
    expect(el.textContent).toContain("abstained (said it did not know)");
    expect(scanEvalsDom(el)).toEqual({ bareNumbers: [], figuresInPlanned: [], figuresOutsideScope: [] });
  });
});
