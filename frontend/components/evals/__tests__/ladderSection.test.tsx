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

  it("renders seven rows (six active + one grouped not-started row) as a semantic table with Area + four step columns, Figure provenance, and no single grades or cost", () => {
    const html = renderToStaticMarkup(React.createElement(LadderSection));

    expect(html).toContain('data-testid="evals-ladder-section"');
    expect(html).toContain('data-testid="evals-ladder-table"');
    expect(html).toContain("<table");
    expect(html).toContain(">Area<");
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
    expect(html).toContain('data-value="48"');
    expect(html).toContain('data-value="218"');
    expect(html).toContain('data-value="164"');
    expect(html).toContain('data-value="125"');
    expect(html).toContain('data-value="130"');
    expect(html).toContain('data-value="2"');
    expect(html).toContain('data-value="56"');
    expect(html).toContain('data-value="0"');
    expect(html).toContain('data-value="72"');
    expect(html).toContain('data-value="70"');
    expect(html).toContain('data-value="200"');
    expect(html).not.toContain('data-value="100"');
    expect(html).not.toContain('data-value="47"');
    expect(html).not.toContain("$");
    expect(html.toLowerCase()).not.toContain("cost");
    expect(html).toContain("#13897");
    expect(html).toContain("#14083");
    expect(html).toContain("#15675");
  });

  it("renders live humanGrades counts and newest dates for Daily cards, Rodeo cards, and Groupings, and 'not available' on error", () => {
    const readyHtml = renderToStaticMarkup(
      React.createElement(LadderSection, {
        ladderGradesState: {
          status: "ready",
          data: {
            daily_cards: { graded: 116, latest_at: "2026-12-15T20:00:00Z" },
            rodeo_cards: { graded: 293, latest_at: "2026-12-15T19:00:00Z" },
            groupings: { graded: 52, latest_at: "2026-12-14T18:00:00Z" },
          },
        },
      }),
    );

    expect(readyHtml).toContain('data-value="116"');
    expect(readyHtml).toContain('dateTime="2026-12-15T20:00:00Z"');
    expect(readyHtml).toContain('data-value="293"');
    expect(readyHtml).toContain('dateTime="2026-12-15T19:00:00Z"');
    expect(readyHtml).toContain('data-value="52"');
    expect(readyHtml).toContain('dateTime="2026-12-14T18:00:00Z"');
    // Badge reflects graded >= 200 (daily_cards=215 -> Met; rodeo=120, groupings=42 -> Under way).
    expect(readyHtml).toContain(">Met<");
    expect(readyHtml).toContain(">Under way<");

    const unavailableHtml = renderToStaticMarkup(
      React.createElement(LadderSection, {
        ladderGradesState: { status: "unavailable" },
      }),
    );
    expect(unavailableHtml).toContain("not available");
  });

  it("renders live Search humanGrades totals, held-back counts only, no 'accuracy', and 'not available' on error", () => {
    const readyHtml = renderToStaticMarkup(
      React.createElement(LadderSection, {
        searchEvalState: {
          status: "ready",
          data: {
            as_of: "2026-12-16T05:00:00Z",
            weighted_by: "search_count",
            practice: {
              searches: 152,
              graded: 152,
              total_weight: 410,
              right_first: 210,
              wrong_first: 115,
              unclear: 25,
              nothing_shown: 60,
            },
            held_back: {
              searches: 48,
              graded: 48,
            },
          },
        },
      }),
    );

    expect(readyHtml).toContain('data-testid="evals-ladder-cell-search-humanGrades"');
    expect(readyHtml).toContain('dateTime="2026-12-16T05:00:00Z"');
    expect(readyHtml).toContain('data-value="152"');
    expect(readyHtml).toContain('data-value="48"');
    expect(readyHtml).toContain('data-value="210"');
    expect(readyHtml).toContain('data-value="115"');
    expect(readyHtml).toContain('data-value="25"');
    expect(readyHtml).toContain('data-value="60"');
    expect(readyHtml).toContain("weighted by how often each is searched");
    expect(readyHtml).toContain("held-back searches kept apart");
    expect(readyHtml).toContain("Right result first");
    expect(readyHtml).toContain("wrong result first");
    expect(readyHtml).toContain("could not tell what they wanted");
    expect(readyHtml).toContain("nothing shown");
    expect(readyHtml.toLowerCase()).not.toContain("accuracy");

    const unavailableHtml = renderToStaticMarkup(
      React.createElement(LadderSection, {
        searchEvalState: { status: "unavailable" },
      }),
    );
    expect(unavailableHtml).toContain('data-testid="evals-ladder-cell-search-humanGrades"');
    const searchHumanCell = unavailableHtml
      .split('data-testid="evals-ladder-cell-search-humanGrades"')[1]
      .split('data-testid="evals-ladder-cell-search-judgeAgreement"')[0];
    expect(searchHumanCell).toContain("not available");
    expect(searchHumanCell).not.toContain('data-value="0"');
  });

  it("marks per-card humanGrades badge 'met' at 200 and 'under way' at 199", () => {
    const html199 = renderToStaticMarkup(
      React.createElement(LadderSection, {
        ladderGradesState: {
          status: "ready",
          data: {
            daily_cards: { graded: 199, latest_at: "2026-12-16T05:00:00Z" },
            rodeo_cards: { graded: 200, latest_at: "2026-12-16T05:00:00Z" },
            groupings: { graded: 42, latest_at: "2026-12-16T05:00:00Z" },
          },
        },
      }),
    );
    const dailyMatch = html199.match(/data-testid="evals-ladder-cell-daily-cards-humanGrades"[\s\S]*?(?=data-testid="evals-ladder-cell-|$)/)?.[0] ?? "";
    const rodeoMatch = html199.match(/data-testid="evals-ladder-cell-rodeo-cards-humanGrades"[\s\S]*?(?=data-testid="evals-ladder-cell-|$)/)?.[0] ?? "";
    expect(dailyMatch).toContain(">Under way<");
    expect(rodeoMatch).toContain(">Met<");
  });
});
