import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import LadderSection from "@/components/evals/LadderSection";
import { LADDER_AREAS, LADDER_STEP_ORDER, type LadderAreaRow } from "@/lib/evals/ladder";

describe("LadderSection (Call 362)", () => {
  beforeEach(() => {
    jest.useFakeTimers({ now: new Date("2026-12-14T20:00:00Z") });
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  it("renders nine rows (eight active + one grouped not-started row) as a semantic table with Area + four step columns, Figure provenance, and no single grades or cost", () => {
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
    expect(html).toContain('data-value="164"');
    expect(html).toContain('data-value="125"');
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

  it("Call 427: separates singles found, combinations found, and ranking on the same pool using invented totals including missing data", () => {
    const defaultHtml = renderToStaticMarkup(React.createElement(LadderSection));
    for (const key of ["singles-found", "combinations-found", "ranking-same-pool"]) {
      expect(defaultHtml).toContain(`data-testid="evals-ladder-row-${key}"`);
    }
    const combosRowDefault =
      defaultHtml.match(/data-testid="evals-ladder-row-combinations-found"[\s\S]*?(?=data-testid="evals-ladder-row-|$)/)?.[0] ?? "";
    const rankingRowDefault =
      defaultHtml.match(/data-testid="evals-ladder-row-ranking-same-pool"[\s\S]*?(?=data-testid="evals-ladder-row-|$)/)?.[0] ?? "";
    for (const stepKey of LADDER_STEP_ORDER) {
      const cell =
        combosRowDefault.match(
          new RegExp(`data-testid="evals-ladder-cell-combinations-found-${stepKey}"[\\s\\S]*?(?=data-testid="evals-ladder-cell-|$)`),
        )?.[0] ?? "";
      expect(cell).toContain("Not measured");
      expect(cell).not.toContain("<time");
      expect(cell).not.toContain('data-evals-figure=""');
    }
    expect(combosRowDefault).not.toContain("no blind trial of real combinations yet");
    const combosNote =
      combosRowDefault.match(/data-testid="evals-ladder-note-combinations-found"[\s\S]*?(?=data-testid="evals-ladder-cell-|$)/)?.[0] ?? "";
    expect(combosNote).toContain('dateTime="2026-12-18"');
    expect(combosNote).toContain('data-value="18"');
    expect(combosNote).toContain('data-value="78"');
    expect(combosNote).toContain('data-value="8"');
    expect(combosNote).toContain('data-value="2"');
    expect(combosNote).toContain('data-value="65"');
    expect(combosNote).toContain('data-value="0"');
    expect(combosNote).toContain('data-value="63"');
    expect(combosNote).toContain("Both AI readers picked the pair as a standout");
    expect(combosNote).toContain("neither AI reader picked either part alone");
    expect(combosNote).toContain("Human appeal is unknown");
    expect(combosNote).not.toContain("Exceptional pairs from ordinary parts");
    expect(combosNote).toContain("7862190625");
    expect(combosNote).toContain("7862548817");
    expect(combosNote).toContain("link recovery only");
    expect(rankingRowDefault).toContain("Not measured");
    expect(rankingRowDefault).not.toContain("<time");

    const inventedAreas: readonly LadderAreaRow[] = [
      {
        key: "singles-found",
        name: "Singles found",
        steps: {
          strongModel: {
            status: "under_way",
            summary: "Invented singles finder run.",
            count: { kind: "pair", before: "Invented singles:", first: 80, middle: "judged with", second: 12, after: "Great." },
            truth: { kind: "last_run", asOf: "2026-12-18", source: { label: "Invented record", href: "https://github.com/alexander-bain/bainluck/issues/14083" } },
          },
          humanGrades: { status: "not_started", summary: "Not measured." },
          judgeAgreement: { status: "not_started", summary: "Not measured." },
          cheaperModel: { status: "not_started", summary: "Not measured." },
        },
      },
      {
        key: "combinations-found",
        name: "Combinations found",
        steps: {
          strongModel: {
            status: "under_way",
            summary: "Invented combination finder run.",
            count: { kind: "ratio", before: "Invented ordinary pairs becoming Great:", numerator: 9, denominator: 60, after: "pairs." },
            truth: { kind: "last_run", asOf: "2026-12-18", source: { label: "Invented record", href: "https://github.com/alexander-bain/bainluck/issues/14083" } },
          },
          humanGrades: { status: "not_started", summary: "Not measured." },
          judgeAgreement: { status: "not_started", summary: "Not measured." },
          cheaperModel: { status: "not_started", summary: "Not measured." },
        },
      },
      {
        key: "ranking-same-pool",
        name: "Ranking on the same pool",
        steps: {
          strongModel: {
            status: "under_way",
            summary: "Invented ranking run.",
            count: { kind: "single", before: "Invented Great in top twenty:", value: 7, after: "items." },
            truth: { kind: "last_run", asOf: "2026-12-18", source: { label: "Invented record", href: "https://github.com/alexander-bain/bainluck/issues/14083" } },
          },
          humanGrades: { status: "not_started", summary: "Not measured." },
          judgeAgreement: { status: "not_started", summary: "Not measured." },
          cheaperModel: { status: "not_started", summary: "Not measured." },
        },
      },
    ];

    const html = renderToStaticMarkup(React.createElement(LadderSection, { areas: inventedAreas }));
    const singlesRow = html.match(/data-testid="evals-ladder-row-singles-found"[\s\S]*?(?=data-testid="evals-ladder-row-|$)/)?.[0] ?? "";
    const combosRow = html.match(/data-testid="evals-ladder-row-combinations-found"[\s\S]*?(?=data-testid="evals-ladder-row-|$)/)?.[0] ?? "";
    const rankingRow = html.match(/data-testid="evals-ladder-row-ranking-same-pool"[\s\S]*?(?=data-testid="evals-ladder-row-|$)/)?.[0] ?? "";

    expect(singlesRow).toContain('data-evals-figure=""');
    expect(singlesRow).toContain('data-value="80"');
    expect(singlesRow).toContain('data-value="12"');
    expect(singlesRow).toContain('dateTime="2026-12-18"');

    expect(combosRow).toContain('data-evals-figure=""');
    expect(combosRow).toContain('data-value="9"');
    expect(combosRow).toContain('data-value="60"');
    expect(combosRow).toContain('dateTime="2026-12-18"');

    expect(rankingRow).toContain('data-evals-figure=""');
    expect(rankingRow).toContain('data-value="7"');
    expect(rankingRow).toContain('dateTime="2026-12-18"');

    for (const row of [singlesRow, combosRow, rankingRow]) {
      const missingCell = row.match(/data-testid="evals-ladder-cell-[^"]+-humanGrades"[\s\S]*?(?=data-testid="evals-ladder-cell-|$)/)?.[0] ?? "";
      expect(missingCell).toContain("Not measured.");
      expect(missingCell).not.toContain('data-value="0"');
      expect(missingCell).not.toContain("<time");
    }
  });
});
