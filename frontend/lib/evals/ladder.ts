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

const SEARCH_ROUND9_DEC_16: FigureTruth = {
  kind: "last_run",
  asOf: "2026-12-16",
  source: {
    label: "Search ninth round",
    href: "https://github.com/alexander-bain/bainluck/issues/15675#issuecomment-7773343076",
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

const FUN_SHORTLIST_DEC_16: FigureTruth = {
  kind: "last_run",
  asOf: "2026-12-16",
  source: {
    label: "Shortlist check",
    href: "https://github.com/alexander-bain/bainluck/issues/14083#issuecomment-7783541643",
  },
};

const FUN_ROUND2_DEC_17: FigureTruth = {
  kind: "last_run",
  asOf: "2026-12-17",
  source: {
    label: "Round two tally",
    href: "https://github.com/alexander-bain/bainluck/issues/14083#issuecomment-7807209293",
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
        status: "under_way",
        summary: "A night of cards the model wrote is graded against a night written by hand.",
        waitsOn: "A person's grades on two such nights",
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
        status: "under_way",
        summary: "Two writers wrote cards for the same markets. A person grades them without knowing which wrote which.",
        waitsOn: "About forty graded cards from each",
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
    key: "fun-or-not",
    name: "Fun or not",
    steps: {
      strongModel: {
        status: "tested_not_yet",
        summary: "Top shortlist picked some linked markets, while pairs stayed low.",
        count: {
          kind: "ratio",
          numerator: 48,
          denominator: 218,
          before: "First five hundred lines found",
          after: "linked picks.",
        },
        truth: FUN_SHORTLIST_DEC_16,
        issueNumber: 14083,
        waitsOn: "Round comparison on posted practice totals",
      },
      humanGrades: {
        status: "under_way",
        summary: "Round two practice totals posted without held-back items.",
        count: {
          kind: "pair",
          before: "Round two complete:",
          first: 164,
          middle: "distinct practice items graded with",
          second: 125,
          after: "kept or marked Great.",
        },
        truth: FUN_ROUND2_DEC_17,
        issueNumber: 14083,
        waitsOn: "Next round and held-back tally",
      },
      judgeAgreement: {
        status: "tested_not_yet",
        summary: "Frozen vote trailed always-Keep on round two.",
        count: {
          kind: "ratio",
          numerator: 130,
          denominator: 164,
          before: "Frozen vote matched on",
          after: "items on Great or not, trailing always-Keep.",
        },
        truth: FUN_ROUND2_DEC_17,
        issueNumber: 14083,
        waitsOn: "Model judge trial reaching eight in ten",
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
        summary: "Ninth round missed everyday queries.",
        count: {
          kind: "ratio",
          numerator: 0,
          denominator: 72,
          before: "In the graded ninth round, everyday combined queries put the right result first on",
          after: "queries.",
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
        status: "tested_not_yet",
        summary: "Top shortlist missed most linked pairs.",
        count: {
          kind: "ratio",
          numerator: 2,
          denominator: 56,
          before: "First five hundred recovered",
          after: "linked pairs.",
        },
        truth: FUN_SHORTLIST_DEC_16,
        issueNumber: 14083,
        waitsOn: "Rule and pair matching fixes",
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
