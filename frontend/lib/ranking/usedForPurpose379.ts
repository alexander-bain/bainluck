/**
 * Call 379 item 3 (#14562): one second-person "Used for" sentence for each of
 * the twelve website-only grading pages outside the seven unified `/grade/label`
 * sets, matching the actual backend route/export reader that consumes each table.
 */

export type GradeUsedForSurface =
  | "morning"
  | "pair"
  | "groupings"
  | "containers"
  | "containers_v2"
  | "forms"
  | "game_nuggets"
  | "scout"
  | "screens"
  | "search"
  | "sets_v2"
  | "size_pairs";

export const CALL379_USED_FOR_COPY: Record<GradeUsedForSurface, string> = {
  morning:
    "Your answers go into the Morning ranking scorecard via the grades export to compare Discover opening-ten slates across days.",
  pair:
    "Your choices are tallied by slate and pair on the admin pair-picks report to see which opening ten won blind.",
  groupings:
    "Your answers are exported to compare proposed grouped cards against their best single member and measure grader agreement.",
  containers:
    "Your answers are stored on the judgments log with a frozen SHA-256 export checksum for manual container-page audits.",
  containers_v2:
    "Your answers are saved on the judgments log with a frozen SHA-256 export checksum to review proposed Kit container pages.",
  forms:
    "Your pile placements are stored on the judgments log and exported as JSON for manual Discover card-form audits.",
  game_nuggets:
    "Your repeat grades are saved per game and date in the nuggets grades report to review pre-game story cards.",
  scout:
    "Your Keep, Fix, and Drop answers are read by the nightly Fun Scout task so future candidate sets do not repeat already-graded sets.",
  screens:
    "Your Fun, Fine, and Wall-of-numbers ratings are stored by screen and date on the admin screen-grades report.",
  search:
    "Your answers are scored by query group in the owner Search evaluation report once all 200 searches are graded.",
  sets_v2:
    "Your Keep, Fix, and Drop answers are read by the nightly Fun Scout task alongside manual SHA-256 set exports.",
  size_pairs:
    "Your picks are saved against the frozen size-pairs slate on the admin size-pairs report to measure judged size calibration.",
};
