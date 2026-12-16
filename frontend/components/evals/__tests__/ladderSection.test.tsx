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

  it("renders six rows (five active + one grouped not-started row), four step cells per row, Under way badges, and Figure provenance", () => {
    const html = renderToStaticMarkup(React.createElement(LadderSection));

    expect(html).toContain('data-testid="evals-ladder-section"');
    expect(html).toContain("Under way");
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

    // Key totals are rendered inside data-evals-figure elements (no hand-typed humanGrades counts)
    expect(html).toContain('data-evals-figure=""');
    expect(html).toContain('data-value="22"');
    expect(html).toContain('data-value="60"');
    expect(html).toContain('data-value="16"');
    expect(html).toContain('data-value="84"');
    expect(html).toContain('data-value="70"');
    expect(html).toContain('data-value="200"');
    expect(html).not.toContain('data-value="100"');
    expect(html).not.toContain('data-value="47"');
    expect(html).toContain("#13897");
    expect(html).toContain("#15675");
  });

  it("renders live humanGrades counts and newest dates for Daily cards, Rodeo cards, and Groupings, and 'not available' on error", () => {
    const readyHtml = renderToStaticMarkup(
      React.createElement(LadderSection, {
        ladderGradesState: {
          status: "ready",
          data: {
            daily_cards: { graded: 116, latest_at: "2026-12-15T20:00:00Z" },
            rodeo_cards: { graded: 128, latest_at: "2026-12-15T19:00:00Z" },
            groupings: { graded: 52, latest_at: "2026-12-14T18:00:00Z" },
          },
        },
      }),
    );

    expect(readyHtml).toContain('data-value="116"');
    expect(readyHtml).toContain('dateTime="2026-12-15T20:00:00Z"');
    expect(readyHtml).toContain('data-value="128"');
    expect(readyHtml).toContain('dateTime="2026-12-15T19:00:00Z"');
    expect(readyHtml).toContain('data-value="52"');
    expect(readyHtml).toContain('dateTime="2026-12-14T18:00:00Z"');

    const unavailableHtml = renderToStaticMarkup(
      React.createElement(LadderSection, {
        ladderGradesState: { status: "unavailable" },
      }),
    );
    expect(unavailableHtml).toContain("not available");
  });
});
