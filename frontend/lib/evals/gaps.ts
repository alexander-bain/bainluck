/**
 * "WHAT WE HAVE NOT TESTED YET" (#12102, S1) — the section an outside reviewer
 * trusts most, so it is the first one built.
 *
 * Sources, all public: the evals story's gaps (§4 of the doc on PR #11951), the
 * calibration audit (§5, §6 and §9 of the doc on PR #11956), the twin exam's
 * stated limits (#11951), and the license bars Alex set in Decide 24a-B.
 *
 * ═══ RULES FOR A ROW ═══
 *
 *   • Words only. A row that needs a measured figure gets it through `Figure`
 *     from the section whose record holds it, never typed here; a date is a
 *     `{placeholder}` that renders as a `<time>`.
 *   • Each row links the OPEN issue that owns the gap. The daily board check
 *     (`backend/app/tasks/board_sentinel.py`) reports a closed owner. A row
 *     with no entry in `gap-targets.json` has no owner to fall back on: it does
 *     not compile, and the page does not load.
 *   • A row leaves in two ways only: its sentence stops being true, or it moves
 *     to another open owner.
 *   • A row whose fix is being built carries a PLANNED chip that names what it
 *     waits on — present tense, no promise of a date (ruling 142).
 *   • `GAPS_REVIEWED_AT` moves only when someone has gone through every row
 *     again; it is the date the LAST REVIEWED chip prints.
 */

import GAP_TARGETS_RAW from "@/lib/evals/data/gap-targets.json";
import { issueRef, type RepoRef } from "@/lib/evals/truth";

export interface GapTargetEntry {
  issue: number;
  target: string | null;
}

export interface GapTargetsRecord {
  as_of: string;
  project_id: string;
  gaps: Record<string, GapTargetEntry>;
}

export const GAP_TARGETS: GapTargetsRecord = GAP_TARGETS_RAW;

export const GAPS_REVIEWED_AT = GAP_TARGETS.as_of;

export interface Gap {
  id: string;
  /**
   * Words only. A date goes in as `{name}` with its value in `dates`, so it
   * renders as a `<time>` the page test can tell from a typed number.
   */
  text: string;
  /** `YYYY-MM` or `YYYY-MM-DD` per `{name}` in `text`. */
  dates?: Record<string, string>;
  ref: RepoRef;
  /** Target date (`YYYY-MM-DD`) on the owning issue's board item, or null when not scheduled yet. */
  target?: string | null;
  /** Present only when the fix is being built; names what it waits on. */
  planned?: { waitingOn: string; ref: RepoRef };
}

/** A row that `gap-targets.json` names an owner for. */
export type GapTargetId = keyof typeof GAP_TARGETS_RAW.gaps;

/** The open issue and rough date of one row. There is no default. */
export function gapOwner(id: GapTargetId): GapTargetEntry {
  const { issue, target } = GAP_TARGETS_RAW.gaps[id];
  return { issue, target };
}

function targetFor(id: GapTargetId): { ref: RepoRef; target: string | null } {
  const { issue, target } = gapOwner(id);
  return { ref: issueRef(issue), target };
}

export const GAPS: readonly Gap[] = [
  {
    id: "combined-probability",
    text: "The combined probability on each card is not graded yet. We grade the sources it is made from, not the combined number itself.",
    ...targetFor("combined-probability"),
  },
  {
    id: "rare-pair-kinds",
    text: "For some kinds of matching pairs there are too few never-seen examples for the AI matcher to earn permission to decide on its own.",
    ...targetFor("rare-pair-kinds"),
  },
  {
    id: "feed-reviewer",
    text: "The AI that looks over the top of the Discover feed each day has not been compared with people's judgments.",
    ...targetFor("feed-reviewer"),
  },
  {
    id: "time-before-result",
    text: "We do not yet show accuracy by how far ahead a forecast was made, such as a week or a day before the result.",
    ...targetFor("time-before-result"),
  },
  {
    id: "cu-fact-labels",
    text: "Two people have not yet labeled the same markets, so we do not know how often people agree on these facts.",
    ...targetFor("cu-fact-labels"),
  },
  {
    id: "cu-scorecard-numbers",
    text: "The scorecard for market understanding has no numbers yet.",
    ...targetFor("cu-scorecard-numbers"),
    planned: { waitingOn: "two-person labels on the sealed set", ref: issueRef(13900) },
  },
  {
    id: "cu-entity-linking",
    text: "Most markets are not yet linked to the real person, team or place they are about. That and the later steps are tracked in one place.",
    ...targetFor("cu-entity-linking"),
  },
];
