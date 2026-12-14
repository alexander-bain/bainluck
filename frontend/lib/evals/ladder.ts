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

const CALL_362_DEC_09: FigureTruth = {
  kind: "reviewed",
  asOf: "2026-12-09",
  source: {
    label: "Written record",
    href: "https://github.com/alexander-bain/bainluck/issues/15141#issuecomment-7711466849",
  },
};

const CALL_362_DEC_07: FigureTruth = {
  kind: "reviewed",
  asOf: "2026-12-07",
  source: {
    label: "Written record",
    href: "https://github.com/alexander-bain/bainluck/issues/15141#issuecomment-7711466849",
  },
};

const SEARCH_BLIND_DEC_14: FigureTruth = {
  kind: "last_run",
  asOf: "2026-12-14",
  source: {
    label: "Search blind comparison",
    href: "https://github.com/alexander-bain/bainluck/issues/15675#issuecomment-7704243068",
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
        status: "under_way",
        summary: "A night of cards the model wrote is graded against a night written by hand.",
        waitsOn: "A person's grades on two such nights",
      },
      humanGrades: {
        status: "under_way",
        summary: "Graded cards.",
        count: {
          kind: "ratio",
          numerator: 60,
          denominator: 200,
          after: "graded, more arriving.",
        },
        truth: CALL_362_DEC_07,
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
        summary: "Halfway to two hundred.",
        count: {
          kind: "ratio",
          numerator: 100,
          denominator: 200,
          after: "graded.",
        },
        truth: CALL_362_DEC_07,
        waitsOn: "One hundred more graded cards",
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
        summary: "Ties what readers get.",
        count: {
          kind: "ratio",
          numerator: 16,
          denominator: 84,
          before: "The new search put the right result first on",
          after: "searches. Today's search did the same.",
        },
        truth: SEARCH_BLIND_DEC_14,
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
        summary: "Started.",
        count: {
          kind: "ratio",
          numerator: 47,
          denominator: 200,
          after: "graded.",
        },
        truth: CALL_362_DEC_09,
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
    key: "collections",
    name: "Collections",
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
  {
    key: "visual-forms",
    name: "Visual forms",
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
  {
    key: "screens",
    name: "Screens",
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
  {
    key: "feed-order",
    name: "Feed order",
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
