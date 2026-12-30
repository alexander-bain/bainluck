import RECORD from "@/lib/evals/data/surface-readings-2026-12-23.json";
import type { ProgramRowId } from "@/lib/evals/programRows";
import { pacificDayLabel, type FigureTruth } from "@/lib/evals/truth";

/**
 * WHAT THE SITE SHOWED ON ONE EVENING, for seven rows that had no number (#14071,
 * #14072, #14076, #14078, #14079, #14080, #14081).
 *
 * The numbers come from the committed record: what
 * `backend/scripts/audit_served_surfaces.py judge` printed over the public
 * answers saved on Dec 23, 6:45 to 8:35 PM PT, plus `words`, the site's own list
 * of banned words run over every different line of ours on Discover, and `pictures`,
 * the picture of each card of its own, judged twice by the name of its file. The
 * record also names each card, line and market that was wrong.
 *
 * One evening sets no bar, so the rows stay "not measured yet" until a reading
 * is repeated and the owner says what counts as met.
 */

const { cards, line_ends, whole_lines, finished_games, player_lines, live, words, pictures } = RECORD;

/** A sentence in parts: our words, and the record's numbers between them. */
export type SentencePart = string | { value: number; text: string };

export interface EveningReading {
  row: ProgramRowId;
  issue: number;
  title: string;
  says: readonly SentencePart[];
  /** What the reading does not show. */
  not: string;
  /** The same numbers in one short line for the admin strip. */
  short: string;
}

export const EVENING_TRUTH: FigureTruth = {
  kind: "last_run",
  asOf: RECORD.read_to,
  source: {
    label: "One evening of public pages, the record",
    href: "https://github.com/alexander-bain/bainluck/blob/master/frontend/lib/evals/data/surface-readings-2026-12-23.json",
  },
};

export const EVENING_COPY = {
  title: "What the site showed on one evening",
  lead: "Read once, by hand. None of these has a bar yet.",
} as const;

const n = (value: number, text = value.toLocaleString("en-US")): SentencePart => ({ value, text });
const lateStarts = whole_lines.late_start.length;
const metAfterTheyOpened = lateStarts - whole_lines.met_at_the_start_and_late.length;

export const EVENING_READINGS: readonly EveningReading[] = [
  {
    row: "one-number-everywhere",
    issue: 14071,
    title: "Do a card and its page show one number?",
    says: [
      "Of ", n(cards.read), " Discover cards, ", n(cards.same), " showed the same chances as the page they open, ",
      n(cards.price_had_just_moved.length), " had just moved and ", n(cards.differs.length), " differed. ",
      n(line_ends.at_the_number), " of ", n(line_ends.read), " chart lines ended at the number above them.",
    ],
    not: "Search rows and game pages are not in it.",
    short: `${cards.same} of ${cards.read} Discover cards like their page, ${cards.differs.length} differ`,
  },
  {
    row: "settled-means-settled",
    issue: 14072,
    title: "Does a finished game show who won?",
    says: [
      n(finished_games.right), " of ", n(finished_games.read),
      " finished NBA games showed the right winner and final score. We marked them finished at most ",
      n(finished_games.minutes_after_the_venue.worst, finished_games.minutes_after_the_venue.worst.toFixed(1)),
      " minutes after the source did.",
    ],
    not: "When a reader first saw the result was not timed, and other sports are not in it. For one more finished game the source gave no answer.",
    short: `${finished_games.right} of ${finished_games.read} finished NBA games right`,
  },
  {
    row: "numbers-fresh",
    issue: 14076,
    title: "Does a live number follow its source?",
    says: [
      "In ", n(live.checks), " checks of ", n(live.games), " NBA games in play, our number was within a point of the source's own ",
      n(live.within_one_point), " times. The widest gap was ", n(live.points_off.worst), " points.",
    ],
    not: "One source only. The other one's public list ran minutes behind, so it could not be the judge.",
    short: `within a point of the source in ${live.within_one_point} of ${live.checks} live NBA checks`,
  },
  {
    row: "props-as-story",
    issue: 14078,
    title: "Are player lines graded right?",
    says: [
      "In ", n(player_lines.games), " finished NBA games, ", n(player_lines.right), " lines agreed with the box score and ",
      n(player_lines.wrong), " did not. ", n(player_lines.left_open),
      " had no result although the box score has the count, all of them for three-pointers.",
    ],
    not: "Which lines a page shows was not judged, and some had already left it. Players who sat out are not counted.",
    short: `${player_lines.right.toLocaleString("en-US")} NBA player lines right, ${player_lines.wrong} wrong, ${player_lines.left_open} left without a result`,
  },
  {
    row: "words-on-page",
    issue: 14079,
    title: "Do our lines read like plain English?",
    says: [
      n(words.banned), " of ", n(words.lines), " different lines we wrote for Discover held a banned word.",
    ],
    not: "The words of market pages and game pages were not read. A word list does not notice a line that misreads the data. A word in a market's own name is not counted.",
    short: `${words.banned} banned words in ${words.lines} of our Discover lines`,
  },
  {
    row: "right-picture",
    issue: 14080,
    title: "Does a card carry the right picture?",
    says: [
      "Of ", n(pictures.told_by_name), " Discover cards whose picture can be told by its name, ", n(pictures.the_thing_itself.length),
      " showed the thing itself, ", n(pictures.general.length), " a general picture of its kind and ", n(pictures.something_else.length),
      " something else.",
    ],
    not: "Photos without a telling name were not judged, nor pictures inside a grouping. Two helpers read the names.",
    short: `${pictures.something_else.length} of ${pictures.told_by_name} card pictures show something else`,
  },
  {
    row: "chart-covers-life",
    issue: 14081,
    title: "Does a chart cover the market's whole life?",
    says: [
      "The whole line was ready for ", n(whole_lines.came_at_once), " of ", n(whole_lines.asked), " Discover markets. Of ",
      n(whole_lines.dated), " lines with a known first day, ", n(whole_lines.from_the_start), " began there. ",
      n(metAfterTheyOpened), " of the other ", n(lateStarts), " are markets we met after they had opened.",
    ],
    not: "Holes inside a line were not looked for.",
    short: `whole line ready for ${whole_lines.came_at_once} of ${whole_lines.asked} markets, ${whole_lines.from_the_start} of ${whole_lines.dated} from the first day`,
  },
];

/** A row's reading in one short line for the admin strip; null for a row without one. */
export function oneEveningText(row: ProgramRowId): string | null {
  const reading = EVENING_READINGS.find((r) => r.row === row);
  return reading ? `evening of ${pacificDayLabel(EVENING_TRUTH.asOf)}: ${reading.short}` : null;
}
