import type { FigureTruth } from "@/lib/evals/truth";

export type LadderStepKey =
  | "strongModel"
  | "humanGrades"
  | "judgeAgreement"
  | "cheaperModel";

export type LadderStatus =
  | "met"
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

const SEARCH_ROUND_8_DEC_14: FigureTruth = {
  kind: "last_run",
  asOf: "2026-12-14",
  source: {
    label: "Search blind comparison",
    href: "https://github.com/alexander-bain/bainluck/issues/15675",
  },
};

const CU_RERUN_DEC_14: FigureTruth = {
  kind: "last_run",
  asOf: "2026-12-14",
  source: {
    label: "Market re-run check",
    href: "https://github.com/alexander-bain/bainluck/issues/11042",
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
        summary: "Machine nights are graded against written ones.",
        truth: CALL_362_DEC_14,
        waitsOn: "Comparison result across machine and written nights",
      },
      humanGrades: {
        status: "tested_not_yet",
        summary: "More arriving.",
        count: {
          kind: "single",
          value: 60,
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
        waitsOn: "Steps one through three",
      },
    },
  },
  {
    key: "rodeo-cards",
    name: "Rodeo cards",
    steps: {
      strongModel: {
        status: "tested_not_yet",
        summary: "Head-to-head batch under way.",
        truth: CALL_362_DEC_14,
        waitsOn: "First blind batch decision",
      },
      humanGrades: {
        status: "tested_not_yet",
        summary: "Halfway to two hundred.",
        count: {
          kind: "single",
          value: 100,
          after: "graded.",
        },
        truth: CALL_362_DEC_07,
        waitsOn: "One hundred more graded cards",
      },
      judgeAgreement: {
        status: "not_started",
        summary: "Not tested.",
        waitsOn: "Step two total",
      },
      cheaperModel: {
        status: "not_started",
        summary: "No test run.",
        waitsOn: "Steps one through three",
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
          kind: "single",
          value: 8,
          before: "Ties what readers get · round",
          after: ".",
        },
        truth: SEARCH_ROUND_8_DEC_14,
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
        summary: "Not tested.",
        waitsOn: "Step two total",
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
        summary: "Second run changed fields.",
        count: {
          kind: "ratio",
          numerator: 70,
          denominator: 200,
          after: "markets changed a core field on a second run.",
        },
        truth: CU_RERUN_DEC_14,
        issueNumber: 11042,
        waitsOn: "Replacement model check",
      },
      humanGrades: {
        status: "not_started",
        summary: "Not counted yet.",
        waitsOn: "Person grades",
      },
      judgeAgreement: {
        status: "not_started",
        summary: "Not started.",
        waitsOn: "Step two total",
      },
      cheaperModel: {
        status: "not_started",
        summary: "Not started.",
        waitsOn: "Steps one through three",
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
        waitsOn: "Forty-pair comparison",
      },
      humanGrades: {
        status: "tested_not_yet",
        summary: "Started.",
        count: {
          kind: "single",
          value: 47,
          after: "graded.",
        },
        truth: CALL_362_DEC_09,
        waitsOn: "Remaining person grades",
      },
      judgeAgreement: {
        status: "not_started",
        summary: "Not started.",
        waitsOn: "Step two total",
      },
      cheaperModel: {
        status: "not_started",
        summary: "Not started.",
        waitsOn: "Steps one through three",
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
        waitsOn: "Step two total",
      },
      cheaperModel: {
        status: "not_started",
        summary: "Not started.",
        waitsOn: "Steps one through three",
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
        waitsOn: "Step two total",
      },
      cheaperModel: {
        status: "not_started",
        summary: "Not started.",
        waitsOn: "Steps one through three",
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
        waitsOn: "Step two total",
      },
      cheaperModel: {
        status: "not_started",
        summary: "Not started.",
        waitsOn: "Steps one through three",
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
        waitsOn: "Step two total",
      },
      cheaperModel: {
        status: "not_started",
        summary: "Not started.",
        waitsOn: "Steps one through three",
      },
    },
  },
] as const;
