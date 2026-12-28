/**
 * Pure types, blind-safe draft builders, and payload formatters for the 1-tap
 * Market Understanding sealed-set fact-labeling round (#13900) under `/grade/label/cu-facts`.
 *
 * Reuses the existing `/api/admin/cu-labeling/*` routes and `cu_fact_labels` table.
 */

export type CuFactSplit = "sealed" | "dev" | "practice";
export type CuFactRole = "helper" | "primary";
export type CuFactScope = "shared_100" | "all";
export type CuFactStructure = "ladder" | "dated_bucket" | "neither";
export type CuFactSubjectMode = "candidate" | "none_of_these" | "not_sure";
export type CuFactDateMode = "date" | "no_single_day" | "cannot_tell";
export type CuFactVerdict = "right" | "wrong" | "abstain";

export interface CuOutcomeOption {
  name?: string;
  label?: string;
  probability?: number | null;
}

export interface CuSubjectsAnswer {
  selection_kind: CuFactSubjectMode | "custom";
  selected?: string[];
}

export interface CuClaimFrame {
  measure?: string | null;
  comparator?: string | null;
  value?: string | null;
  unit?: string | null;
  horizon_kind?: string | null;
  window_date?: string | null;
  raw?: Record<string, string | null>;
}

export interface CuStoredLabel {
  id?: number;
  rater?: string;
  role?: string;
  subjects_answer?: CuSubjectsAnswer | null;
  event_date_answer?: string | null;
  no_single_day?: boolean;
  geography_answer?: string | null;
  structure_answer?: string | null;
  claim_frame?: CuClaimFrame | null;
  stakes?: number | null;
  breadth?: number | null;
  evidence_note?: string | null;
  flagged_unsure?: boolean;
  revision_count?: number;
}

export interface CuClaimVocabulary {
  measures: string[];
  comparators: string[];
  horizon_kinds: string[];
  special_options: string[];
}

export interface CuPracticeStatus {
  completed?: number;
  total?: number;
  correct?: number;
  pass_threshold?: number;
  unlocked_sealed?: boolean;
  needs_retry?: boolean;
}

export interface CuFactQueueItem {
  market_id: number;
  title: string;
  source: string;
  category: string;
  draw_bucket?: string | null;
  rules_text?: string;
  linked_start?: string | null;
  resolution_date?: string | null;
  venue_url?: string | null;
  venue_link_label?: string | null;
  outcomes?: CuOutcomeOption[];
  outcome_names?: string[];
  subject_candidates: string[];
  date_candidates: string[];
  own_label?: CuStoredLabel | null;
  pair_complete?: boolean;
  peer_labels?: CuStoredLabel[];
  disagreeing_fact_fields?: string[];
  is_retry?: boolean;
}

export interface CuFactQueueResponse {
  split: CuFactSplit;
  role: string;
  scope: CuFactScope;
  rater: string;
  dataset_file_present: boolean;
  dataset_file_missing_message?: string | null;
  sealed_locked: boolean;
  practice_status?: CuPracticeStatus;
  own_revision_summary?: {
    total_finished: number;
    flagged_unsure_count: number;
    cards_revised: number;
    answers_changed: number;
  };
  claim_vocabulary?: CuClaimVocabulary;
  total_in_scope: number;
  completed_by_rater: number;
  remaining: number;
  items: CuFactQueueItem[];
}

export interface CuFactDraft {
  subjectMode: CuFactSubjectMode | null;
  selectedSubjects: string[];
  dateMode: CuFactDateMode | null;
  eventDate: string;
  geography: string;
  countryCode: string;
  structure: CuFactStructure;
  measure: string;
  comparator: string;
  thresholdValue: string;
  thresholdUnit: string;
  horizonKind: string;
  windowDate: string;
  stakes: number | null;
  breadth: number | null;
  flaggedUnsure: boolean;
  evidenceNote: string;
  factVerdicts: {
    subject: CuFactVerdict | null;
    measure: CuFactVerdict | null;
    window: CuFactVerdict | null;
    threshold: CuFactVerdict | null;
  };
}

export interface CuFactHistoryEntry {
  marketId: number;
  item: CuFactQueueItem;
  draft: CuFactDraft;
  savedAt: string;
  revised: boolean;
}

const GEO_LABELS: Record<string, string> = {
  us: "US",
  global: "Global",
  local: "Local",
};

const STRUCTURE_LABELS: Record<CuFactStructure, string> = {
  neither: "Neither",
  ladder: "Ladder",
  dated_bucket: "Dated buckets",
};

export function plainGeoLabel(value: string): string {
  return GEO_LABELS[value] ?? value.toUpperCase();
}

export function plainStructureLabel(value: CuFactStructure): string {
  return STRUCTURE_LABELS[value];
}

export function plainVocabLabel(raw: string): string {
  if (raw === "none_of_these") return "None of these";
  return raw
    .replace(/_/g, " ")
    .replace(/\b[a-z]/g, (ch) => ch.toUpperCase());
}

const FACT_VERDICT_SLOTS: ReadonlyArray<keyof CuFactDraft["factVerdicts"]> = [
  "subject",
  "measure",
  "window",
  "threshold",
];

const FACT_VERDICT_SEGMENT_RE =
  /^facts=((?:subject|measure|window|threshold):(?:right|wrong|abstain)(?:,(?:subject|measure|window|threshold):(?:right|wrong|abstain))*)$/;

export function parseEvidenceNoteAndVerdicts(rawNote: string | null | undefined): {
  evidenceNote: string;
  factVerdicts: CuFactDraft["factVerdicts"];
} {
  const factVerdicts: CuFactDraft["factVerdicts"] = {
    subject: null,
    measure: null,
    window: null,
    threshold: null,
  };
  const freeTextParts: string[] = [];
  const trimmed = String(rawNote ?? "").trim();
  if (trimmed) {
    for (const part of trimmed.split("|").map((s) => s.trim()).filter(Boolean)) {
      const match = FACT_VERDICT_SEGMENT_RE.exec(part);
      if (match) {
        for (const pair of match[1].split(",")) {
          const [slot, verdict] = pair.split(":") as [
            keyof CuFactDraft["factVerdicts"],
            CuFactVerdict,
          ];
          factVerdicts[slot] = verdict;
        }
      } else {
        freeTextParts.push(part);
      }
    }
  }
  return {
    evidenceNote: freeTextParts.join(" | "),
    factVerdicts,
  };
}

export function emptyDraft(): CuFactDraft {
  return {
    subjectMode: null,
    selectedSubjects: [],
    dateMode: null,
    eventDate: "",
    geography: "",
    countryCode: "",
    structure: "neither",
    measure: "",
    comparator: "",
    thresholdValue: "",
    thresholdUnit: "",
    horizonKind: "",
    windowDate: "",
    stakes: null,
    breadth: null,
    flaggedUnsure: false,
    evidenceNote: "",
    factVerdicts: {
      subject: null,
      measure: null,
      window: null,
      threshold: null,
    },
  };
}

/**
 * Build a draft strictly from the current grader's own prior label (or blank).
 * Never reads `peer_labels`, preserving blind two-person isolation.
 */
export function buildInitialDraft(item: CuFactQueueItem): CuFactDraft {
  const own = item.own_label;
  if (!own) return emptyDraft();

  const draft = emptyDraft();
  const sub = own.subjects_answer;
  if (sub?.selection_kind === "none_of_these") {
    draft.subjectMode = "none_of_these";
  } else if (sub?.selection_kind === "not_sure") {
    draft.subjectMode = "not_sure";
  } else if (
    (sub?.selection_kind === "candidate" || sub?.selection_kind === "custom") &&
    Array.isArray(sub?.selected) &&
    sub.selected.length > 0
  ) {
    draft.subjectMode = "candidate";
    draft.selectedSubjects = [...sub.selected];
  }

  if (own.no_single_day) {
    draft.dateMode = "no_single_day";
  } else if (own.event_date_answer === "cannot_tell" || own.event_date_answer === "date_unknown") {
    draft.dateMode = "cannot_tell";
  } else if (own.event_date_answer) {
    draft.dateMode = "date";
    draft.eventDate = own.event_date_answer;
  }

  const geo = String(own.geography_answer ?? "").trim().toLowerCase();
  if (geo.startsWith("country:")) {
    draft.geography = "country";
    draft.countryCode = geo.slice("country:".length).toUpperCase();
  } else if (geo) {
    draft.geography = geo;
  }

  if (
    own.structure_answer === "ladder" ||
    own.structure_answer === "dated_bucket" ||
    own.structure_answer === "neither"
  ) {
    draft.structure = own.structure_answer;
  }

  const cf = own.claim_frame;
  if (cf && typeof cf === "object") {
    draft.measure = cf.measure ?? cf.raw?.measure ?? "";
    draft.comparator = cf.comparator ?? cf.raw?.comparator ?? "";
    draft.thresholdValue = cf.value ?? cf.raw?.value ?? "";
    draft.thresholdUnit = cf.unit ?? cf.raw?.unit ?? "";
    draft.horizonKind = cf.horizon_kind ?? cf.raw?.horizon_kind ?? "";
    draft.windowDate = cf.window_date ?? cf.raw?.window_date ?? "";
  }

  if (typeof own.stakes === "number") draft.stakes = own.stakes;
  if (typeof own.breadth === "number") draft.breadth = own.breadth;
  draft.flaggedUnsure = Boolean(own.flagged_unsure);
  const parsedNote = parseEvidenceNoteAndVerdicts(own.evidence_note);
  draft.evidenceNote = parsedNote.evidenceNote;
  draft.factVerdicts = parsedNote.factVerdicts;
  return draft;
}

export function resolveGeographySubmission(draft: CuFactDraft): string {
  if (draft.geography === "country") {
    const code = draft.countryCode.trim().toUpperCase();
    return code ? `country:${code}` : "";
  }
  return draft.geography;
}

export function draftCompletionMissing(draft: CuFactDraft): string[] {
  const missing: string[] = [];
  if (
    !draft.subjectMode ||
    (draft.subjectMode === "candidate" && draft.selectedSubjects.length === 0)
  ) {
    missing.push("who or what");
  }
  if (!draft.dateMode || (draft.dateMode === "date" && !draft.eventDate.trim())) {
    missing.push("event day or window");
  }
  if (!resolveGeographySubmission(draft)) {
    missing.push("region");
  }
  if (draft.stakes === null) missing.push("stakes (1-5)");
  if (draft.breadth === null) missing.push("breadth (1-5)");
  return missing;
}

export function buildCuLabelPayload({
  split,
  role,
  rater,
  marketId,
  draft,
}: {
  split: CuFactSplit;
  role: CuFactRole;
  rater: string;
  marketId: number;
  draft: CuFactDraft;
}): Record<string, unknown> {
  const subjects_answer =
    draft.subjectMode === "candidate"
      ? { selection_kind: "candidate", selected: [...draft.selectedSubjects] }
      : { selection_kind: draft.subjectMode ?? "not_sure", selected: [] };

  const no_single_day = draft.dateMode === "no_single_day";
  const event_date_answer =
    draft.dateMode === "no_single_day"
      ? null
      : draft.dateMode === "cannot_tell"
        ? "cannot_tell"
        : draft.eventDate.trim() || "cannot_tell";

  const claimHasContent = Boolean(
    draft.measure.trim() ||
      draft.comparator.trim() ||
      draft.thresholdValue.trim() ||
      draft.thresholdUnit.trim() ||
      draft.horizonKind.trim() ||
      draft.windowDate.trim(),
  );

  const claim_frame = claimHasContent
    ? {
        measure: draft.measure.trim() || null,
        comparator: draft.comparator.trim() || null,
        value: draft.thresholdValue.trim() || null,
        unit: draft.thresholdUnit.trim() || null,
        horizon_kind: draft.horizonKind.trim() || null,
        window_date: draft.windowDate.trim() || null,
      }
    : null;

  const hasAbstainVerdict = Object.values(draft.factVerdicts).some((v) => v === "abstain");
  const verdictNotes = FACT_VERDICT_SLOTS.filter((k) => draft.factVerdicts[k] !== null).map(
    (k) => `${k}:${draft.factVerdicts[k]}`,
  );
  const { evidenceNote: cleanNote } = parseEvidenceNoteAndVerdicts(draft.evidenceNote);
  const mergedNote =
    verdictNotes.length > 0
      ? [cleanNote, `facts=${verdictNotes.join(",")}`].filter(Boolean).join(" | ")
      : cleanNote;

  return {
    dataset_split: split,
    market_id: marketId,
    rater: rater.trim(),
    role,
    subjects_answer,
    event_date_answer,
    no_single_day,
    geography_answer: resolveGeographySubmission(draft),
    structure_answer: draft.structure,
    claim_frame,
    stakes: draft.stakes,
    breadth: draft.breadth,
    evidence_note: mergedNote || null,
    flagged_unsure: draft.flaggedUnsure || hasAbstainVerdict,
  };
}
