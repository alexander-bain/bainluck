import type { FigureTruth } from "@/lib/evals/truth";

export type LadderStepKey =
  | "strongModel"
  | "humanGrades"
  | "judgeAgreement"
  | "cheaperModel";

export type LadderStatus =
  | "met"
  | "under_way"
  | "tested_not_yet"
  | "not_started"
  | "not_applicable";

export type LadderCount =
  | {
      kind: "single";
      value: number;
      before?: string;
      after: string;
    }
  | {
      kind: "ratio";
      numerator: number;
      denominator: number;
      before?: string;
      after: string;
    }
  | {
      kind: "pair";
      before: string;
      first: number;
      middle: string;
      second: number;
      after: string;
    };

export interface LadderCell {
  status: LadderStatus;
  summary: string;
  count?: LadderCount;
  truth?: FigureTruth;
  waitsOn?: string;
  issueNumber?: number;
}

export interface LadderAreaRow {
  key: string;
  name: string;
  steps: Record<LadderStepKey, LadderCell>;
}

const CALL_362_DEC_14: FigureTruth = {
  kind: "last_run",
  asOf: "2026-12-14",
  source: {
    label: "Written record",
    href: "https://github.com/alexander-bain/bainluck/issues/15141#issuecomment-7711466849",
  },
};

const DAILY_PRACTICE_DEC_16: FigureTruth = {
  kind: "last_run",
  asOf: "2026-12-16",
  source: {
    label: "Daily practice check",
    href: "https://github.com/alexander-bain/bainluck/issues/14083#issuecomment-7774459345",
  },
};

const RODEO_PRACTICE_DEC_16: FigureTruth = {
  kind: "last_run",
  asOf: "2026-12-16",
  source: {
    label: "Rodeo practice check",
    href: "https://github.com/alexander-bain/bainluck/issues/14083#issuecomment-7773471008",
  },
};

const SEARCH_ROUND9_DEC_16: FigureTruth = {
  kind: "last_run",
  asOf: "2026-12-16",
  source: {
    label: "Search ninth round",
    href: "https://github.com/alexander-bain/bainluck/issues/15675#issuecomment-7774134197",
  },
};

const CU_RERUN_NOV_27: FigureTruth = {
  kind: "last_run",
  asOf: "2026-11-27",
  source: {
    label: "Market re-run check",
    href: "https://github.com/alexander-bain/bainluck/issues/13897#issuecomment-7240781956",
  },
};

export const LADDER_STEP_ORDER: readonly LadderStepKey[] = [
  "strongModel",
  "humanGrades",
  "judgeAgreement",
  "cheaperModel",
];

/**
 * First ladder record from Call 362 (Decisions 803: A and 804: A).
 * Totals only: never a card's words, a single grade, or a grader's name.
 */
export const LADDER_AREAS: readonly LadderAreaRow[] = [
  {
    key: "daily-cards",
    name: "Daily cards",
    steps: {
      strongModel: {
        status: "tested_not_yet",
        summary: "Below the thirty-of-forty-seven baseline.",
        count: {
          kind: "ratio",
          numerator: 25,
          denominator: 47,
          before: "Matched the owner's use-or-hold decision on",
          after: "previously seen Daily practice cards (choosing use matched thirty).",
        },
        truth: DAILY_PRACTICE_DEC_16,
        issueNumber: 14083,
        waitsOn: "More person grades and a stronger Daily card rule",
      },
      humanGrades: {
        status: "under_way",
        summary: "Read from the server.",
        waitsOn: "Two hundred graded cards with fifty held back",
      },
      judgeAgreement: {
        status: "tested_not_yet",
        summary: "Below the eight-in-ten bar.",
        count: {
          kind: "ratio",
          numerator: 22,
          denominator: 60,
          before: "The judge agreed with a person on",
          after: "items.",
        },
        truth: CALL_362_DEC_14,
        waitsOn: "More grades and a judge check on unseen items",
      },
      cheaperModel: {
        status: "not_started",
        summary: "No test run.",
        waitsOn: "Earlier steps",
      },
    },
  },
  {
    key: "rodeo-cards",
    name: "Rodeo cards",
    steps: {
      strongModel: {
        status: "tested_not_yet",
        summary: "Tied choosing Keep every time.",
        count: {
          kind: "ratio",
          numerator: 14,
          denominator: 21,
          before: "Matched the owner on",
          after: "Rodeo practice cards, tying choosing Keep every time.",
        },
        truth: RODEO_PRACTICE_DEC_16,
        issueNumber: 14083,
        waitsOn: "More person grades before opening the held-back set",
      },
      humanGrades: {
        status: "under_way",
        summary: "Read from the server.",
        waitsOn: "Two hundred person grades",
      },
      judgeAgreement: {
        status: "not_started",
        summary: "Not tested yet.",
        waitsOn: "Two hundred person grades",
      },
      cheaperModel: {
        status: "not_started",
        summary: "No test run.",
        waitsOn: "Earlier steps",
      },
    },
  },
  {
    key: "search",
    name: "Search",
    steps: {
      strongModel: {
        status: "tested_not_yet",
        summary: "Ninth round top-six internal result.",
        count: {
          kind: "ratio",
          numerator: 57,
          denominator: 72,
          before: "In the ninth round, the right result landed in the top six on",
          after: "queries (none served).",
        },
        truth: SEARCH_ROUND9_DEC_16,
        issueNumber: 15675,
        waitsOn: "A build that beats what readers see today",
      },
      humanGrades: {
        status: "not_started",
        summary: "None yet.",
        waitsOn: "First two hundred searches graded by a person",
      },
      judgeAgreement: {
        status: "not_started",
        summary: "Not tested yet.",
        waitsOn: "Two hundred person grades",
      },
      cheaperModel: {
        status: "not_applicable",
        summary: "Does not apply, the matcher is code.",
      },
    },
  },
  {
    key: "content-understanding",
    name: "Content understanding",
    steps: {
      strongModel: {
        status: "tested_not_yet",
        summary: "Second run changed answers.",
        count: {
          kind: "pair",
          before: "Asked twice about the same",
          first: 200,
          middle: "markets, it changed at least one of its answers on",
          second: 70,
          after: ".",
        },
        truth: CU_RERUN_NOV_27,
        issueNumber: 13897,
        waitsOn: "Replacement model check",
      },
      humanGrades: {
        status: "not_started",
        summary: "Not counted yet.",
        waitsOn: "Two hundred person grades",
      },
      judgeAgreement: {
        status: "not_started",
        summary: "Not started.",
        waitsOn: "Two hundred person grades",
      },
      cheaperModel: {
        status: "not_started",
        summary: "Not started.",
        waitsOn: "Earlier steps",
      },
    },
  },
  {
    key: "groupings",
    name: "Groupings",
    steps: {
      strongModel: {
        status: "not_started",
        summary: "Not measured.",
        waitsOn: "Forty blind picks",
      },
      humanGrades: {
        status: "under_way",
        summary: "Read from the server.",
        waitsOn: "Remaining person grades",
      },
      judgeAgreement: {
        status: "not_started",
        summary: "Not started.",
        waitsOn: "Two hundred person grades",
      },
      cheaperModel: {
        status: "not_started",
        summary: "Not started.",
        waitsOn: "Earlier steps",
      },
    },
  },
  {
    key: "not-started-areas",
    name: "Collections, visual forms, screens, feed order",
    steps: {
      strongModel: {
        status: "not_started",
        summary: "Not measured.",
        waitsOn: "Forty blind picks",
      },
      humanGrades: {
        status: "not_started",
        summary: "Not counted yet.",
        waitsOn: "Two hundred person grades",
      },
      judgeAgreement: {
        status: "not_started",
        summary: "Not started.",
        waitsOn: "Two hundred person grades",
      },
      cheaperModel: {
        status: "not_started",
        summary: "Not started.",
        waitsOn: "Earlier steps",
      },
    },
  },
] as const;
