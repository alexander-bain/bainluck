/**
 * Call 379 item 3 (#14562): one plain second-person sentence for each of the
 * twelve website-only grading pages outside the seven unified `/grade/label`
 * sets, stating what each set's answers are for (and noting plainly where
 * nothing reads them automatically yet).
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

const SCOUT_DEDUPE_SENTENCE =
  "Your answers tell the nightly scout which sets you have already judged, so it brings you new ones and not repeats.";

export const CALL379_USED_FOR_COPY: Record<GradeUsedForSurface, string> = {
  morning:
    "Your answers score each day's first ten Discover cards, so we can tell whether the feed opens with better cards than it did before.",
  pair:
    "Your picks say which of two ways of ordering the first ten cards is better, with the labels hidden, so we know which to ship.",
  groupings:
    "Your answers tell us when a group of markets reads better as one card than its best single market, so groups show only where they help.",
  scout: SCOUT_DEDUPE_SENTENCE,
  sets_v2: SCOUT_DEDUPE_SENTENCE,
  search:
    "Your answers score Search by kind of search from the searches that could be graded, so we know which kinds to fix first.",
  size_pairs:
    "Your picks check whether a card's size on screen matches how big its story is, so sizing can be tuned.",
  containers:
    "Your answers are a record of which collection pages read well. Nothing changes from them automatically yet.",
  containers_v2:
    "Your answers are a record of which proposed collection pages read well. Nothing changes from them automatically yet.",
  forms:
    "Your piles record which card layout suits which kind of market. Nothing changes from them automatically yet.",
  game_nuggets:
    "Your grades record which pre-game story cards are worth showing. Nothing changes from them automatically yet.",
  screens:
    "Your ratings record which screens are fun and which are a wall of numbers. Nothing changes from them automatically yet.",
};
