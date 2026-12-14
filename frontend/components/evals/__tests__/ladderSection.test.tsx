import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import LadderSection from "@/components/evals/LadderSection";
import { LADDER_AREAS, LADDER_STEP_ORDER } from "@/lib/evals/ladder";

describe("LadderSection (Call 362)", () => {
  beforeEach(() => {
    jest.useFakeTimers({ now: new Date("2026-12-14T20:00:00Z") });
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  it("renders all nine area rows and four step cells per row with Figure provenance", () => {
    const html = renderToStaticMarkup(React.createElement(LadderSection));

    expect(html).toContain('data-testid="evals-ladder-section"');
    for (const area of LADDER_AREAS) {
      expect(html).toContain(`data-testid="evals-ladder-row-${area.key}"`);
      expect(html).toContain(area.name);
      for (const stepKey of LADDER_STEP_ORDER) {
        const cell = area.steps[stepKey];
        if (cell.truth) {
          expect(html).toContain(`dateTime="${cell.truth.asOf}"`);
        }
      }
    }

    // Key Call 362 totals are rendered inside data-evals-figure elements
    expect(html).toContain('data-evals-figure=""');
    expect(html).toContain('data-value="22"');
    expect(html).toContain('data-value="60"');
    expect(html).toContain('data-value="100"');
    expect(html).toContain('data-value="8"');
    expect(html).toContain('data-value="70"');
    expect(html).toContain('data-value="200"');
    expect(html).toContain('data-value="47"');
  });
});
