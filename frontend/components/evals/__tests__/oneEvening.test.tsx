/** @jest-environment jsdom */
/**
 * Seven rows' first numbers on /evals and in the admin strip (#14071, #14072,
 * #14076, #14078, #14079, #14080, #14081): every number is the committed record's, every
 * row says what the reading does not show, and none of them claims a bar.
 */
import { act } from "react";
import { createRoot } from "react-dom/client";

import TopScreen from "@/components/evals/TopScreen";
import { ALL_COPY_BANS, SUPPLIER_PROSE_BANS, VENUE_BANS, findBannedCopy } from "@/lib/copyBans";
import { EVALS_COPY_RULES } from "@/lib/evals/copyRules";
import RECORD from "@/lib/evals/data/surface-readings-2026-12-23.json";
import { EVENING_READINGS, EVENING_COPY, EVENING_TRUTH, oneEveningText } from "@/lib/evals/oneEvening";
import { PROGRAM_ROWS, buildAdminEvalRows } from "@/lib/evals/programRows";
import { scanEvalsDom } from "@/lib/evals/scanEvalsDom";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const BANS = [...ALL_COPY_BANS, ...SUPPLIER_PROSE_BANS, ...VENUE_BANS, ...EVALS_COPY_RULES];

beforeEach(() => jest.useFakeTimers({ now: new Date("2026-12-26T18:00:00Z") }));
afterEach(() => jest.useRealTimers());

/** What a reader sees of one reading, as text. */
function shown(): { block: Element; text: (row: string) => string; done: () => void } {
  const el = document.createElement("div");
  document.body.appendChild(el);
  const root = createRoot(el);
  act(() => root.render(<TopScreen forward={{ status: "unavailable" }} study={null} results={null} watchers={null} />));
  const block = el.querySelector('[data-evals-observation="one-evening"]')!;
  return {
    block,
    text: (row) => (block.querySelector(`[data-evals-reading="${row}"]`)!.textContent ?? "").replace(/\s+/g, " "),
    done: () => {
      act(() => root.unmount());
      el.remove();
    },
  };
}

describe("one evening's readings", () => {
  it("shows the record's numbers in plain sentences", () => {
    const page = shown();
    expect(page.text("one-number-everywhere")).toContain(
      "Of 104 Discover cards, 92 showed the same chances as the page they open, 3 had just moved and 9 differed. 75 of 76 chart lines"
    );
    expect(page.text("settled-means-settled")).toContain("23 of 23 finished NBA games showed the right winner and final score.");
    expect(page.text("settled-means-settled")).toContain("at most 2.7 minutes after the source did.");
    expect(page.text("numbers-fresh")).toContain("In 55 checks of 4 NBA games in play");
    expect(page.text("numbers-fresh")).toContain("51 times. The widest gap was 5 points.");
    expect(page.text("props-as-story")).toContain("In 10 finished NBA games, 2,875 lines agreed with the box score and 0 did not. 51 had no result");
    expect(page.text("words-on-page")).toContain("0 of 209 different lines we wrote for Discover held a banned word.");
    expect(page.text("right-picture")).toContain("Of 56 Discover cards whose picture can be told by its name, 24 showed the thing itself, 19 a general picture of its kind and 13 something else.");
    expect(page.text("chart-covers-life")).toContain("ready for 28 of 104 Discover markets. Of 27 lines with a known first day, 12 began there. 14 of the other 15");
    page.done();
  });

  it("labels every number and links every row's issue", () => {
    const page = shown();
    const { bareNumbers, figuresInPlanned, figuresOutsideScope } = scanEvalsDom(page.block);
    expect({ bareNumbers, figuresInPlanned, figuresOutsideScope }).toEqual({ bareNumbers: [], figuresInPlanned: [], figuresOutsideScope: [] });
    for (const { row, issue } of EVENING_READINGS) {
      expect(page.block.querySelector(`[data-evals-reading="${row}"] a[href$="/issues/${issue}"]`)).not.toBeNull();
      expect(PROGRAM_ROWS.find((spec) => spec.id === row)?.issue).toBe(issue);
    }
    page.done();
  });

  it("keeps to the page's wording rules, and says in each row what is missing", () => {
    const words = [EVENING_COPY.title, EVENING_COPY.lead, EVENING_TRUTH.source.label];
    for (const { title, says, not } of EVENING_READINGS) {
      expect(not).toMatch(/\bnot\b/i);
      words.push(title, not, ...says.filter((part): part is string => typeof part === "string"));
    }
    for (const text of words) {
      expect(text).not.toMatch(/\d/);
      expect(findBannedCopy(text, BANS)).toEqual([]);
    }
  });

  it("counts add up in the record", () => {
    const { cards, line_ends, whole_lines, finished_games, player_lines, live, pictures } = RECORD;
    const judged = [...pictures.the_thing_itself, ...pictures.general, ...pictures.something_else];
    expect(judged).toHaveLength(pictures.told_by_name);
    expect(new Set(judged).size).toBe(judged.length);
    expect(pictures.told_by_name + pictures.photo_without_a_telling_name + pictures.no_picture).toBe(pictures.cards);
    expect(cards.same + cards.price_had_just_moved.length + cards.differs.length).toBe(cards.read);
    expect(line_ends.at_the_number + line_ends.elsewhere.length).toBe(line_ends.read);
    expect(whole_lines.from_the_start + whole_lines.late_start.length).toBe(whole_lines.dated);
    expect(finished_games.right + finished_games.wrong.length).toBe(finished_games.read);
    expect(player_lines.left_open_lines).toHaveLength(player_lines.left_open);
    expect(new Set(player_lines.left_open_lines.map((line) => line.count))).toEqual(new Set(["three pointers"]));
    expect(player_lines.wrong_lines).toHaveLength(player_lines.wrong);
    expect(live.within_one_point).toBeLessThanOrEqual(live.checks);
    expect(whole_lines.dated).toBeLessThanOrEqual(whole_lines.came_at_once);
    expect(finished_games.not_judged).toHaveLength(1);
  });

  it("gives the admin strip the numbers and no verdict", () => {
    const rows = buildAdminEvalRows({
      forward: { status: "unavailable" },
      scoreboard: null,
      reviewerResults: null,
      reviewerStudy: null,
      watchers: null,
      now: new Date(),
    });
    for (const { row, short } of EVENING_READINGS) {
      const strip = rows.find((r) => r.id === row)!;
      expect(strip.status).toBe("unmeasured");
      expect(strip.todayText).toMatch(/^not measured yet/);
      expect(strip.todayText).toContain(`evening of Dec 23: ${short}`);
    }
    expect(rows.find((r) => r.id === "biggest-first")!.todayText).toBe("not measured yet");
    expect(oneEveningText("biggest-first")).toBeNull();
  });
});
